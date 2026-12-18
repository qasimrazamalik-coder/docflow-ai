"""The document workflow: a fixed sequence of steps, each tracked in the jobs table so the UI can show progress.

extract_text -> chunk_and_index -> extract_fields -> run_checks -> summarize -> generate_insights -> build_report

The workflow is resumable. Each finished step stores its result in jobs.state, and `advance` runs the remaining
steps. Locally a background task runs them all at once; on serverless hosts the browser calls
/api/jobs/{id}/advance, which runs steps until a time budget is used, so no request runs long enough to time out.
"""

import logging
import time
import uuid
from collections.abc import Callable
from datetime import datetime, timedelta, timezone

from sqlalchemy import delete, insert, select, update

from . import local_ai
from .checks import integrity_check, run_type_checks, summarize_checks
from .config import Settings
from .db import chunks, document_files, documents, get_engine, has_pgvector, jobs, reports
from .ingestion import NO_TEXT_MESSAGE, IngestionError, Page, chunk_pages, clean_text, extract_text, scanned_pages
from .llm import AIRouter, Usage, fence, looks_like_injection
from .report import render_markdown
from .retrieval import get_embedder, store_vectors
from .schemas import Check, ExtractedInfo, Insights

log = logging.getLogger("docflow.pipeline")

STEPS = [
    "extract_text", "chunk_and_index", "extract_fields", "run_checks", "summarize", "generate_insights", "build_report"
]
LEASE_SECONDS = 900  # a worker that has not finished by then is presumed dead and the job can be resumed
# Serverless (client-driven) mode: a function is killed after Vercel's default 300 s limit, so a lease never
# needs to outlive one call by much; a killed call's job is picked up again after this.
CLIENT_LEASE_SECONDS = 330


def now() -> datetime:
    return datetime.now(timezone.utc)


def initial_steps() -> list[dict]:
    return [
        {"name": name, "status": "pending", "started_at": None, "finished_at": None, "detail": ""} for name in STEPS
    ]


def usage_note(usage: Usage) -> str:
    """Model, tokens and cost of one AI call, shown on the workflow step."""
    if usage.cached:
        return f"model={usage.model} (cached, $0)"
    if not usage.total_tokens:
        return f"model={usage.model}"
    return f"model={usage.model}; {usage.total_tokens:,} tokens; ${usage.cost_usd:.4f}"


def _aware(value: datetime | None) -> datetime | None:
    if value is not None and value.tzinfo is None:  # SQLite returns naive datetimes
        return value.replace(tzinfo=timezone.utc)
    return value


def claim(job_id: str, lease_seconds: int = LEASE_SECONDS) -> dict | None:
    """Take the job if it is waiting for a worker, or if its worker's lease ran out. Returns the job row, or None
    when another worker holds it or it is finished. The conditional update makes two concurrent claims safe."""
    with get_engine().begin() as conn:
        row = conn.execute(select(jobs).where(jobs.c.id == job_id)).mappings().first()
        if not row:
            return None
        lease = _aware(row["lease_until"])
        free = row["status"] in ("queued", "waiting") or (row["status"] == "running" and (not lease or lease < now()))
        if not free:
            return None
        condition = (jobs.c.id == job_id) & (jobs.c.status == row["status"])
        condition &= jobs.c.lease_until.is_(None) if row["lease_until"] is None else jobs.c.lease_until == row["lease_until"]
        taken = conn.execute(
            update(jobs).where(condition).values(status="running", lease_until=now() + timedelta(seconds=lease_seconds))
        ).rowcount
        return dict(row) if taken else None


class JobTracker:
    def __init__(self, job: dict) -> None:
        self.job_id = job["id"]
        self.steps: list[dict] = job["steps"]
        # A job queued before a step was added to STEPS lacks it: add it as pending, in order.
        names = [s["name"] for s in self.steps]
        for i, name in enumerate(STEPS):
            if name not in names:
                self.steps.insert(min(i, len(self.steps)), {
                    "name": name, "status": "pending", "started_at": None, "finished_at": None, "detail": ""
                })
                names.insert(min(i, len(names)), name)
        self.state: dict = job.get("state") or {}

    def _save(self, **extra) -> None:
        with get_engine().begin() as conn:
            conn.execute(
                update(jobs).where(jobs.c.id == self.job_id).values(steps=self.steps, state=self.state, **extra)
            )

    def done(self, name: str) -> bool:
        return next(s for s in self.steps if s["name"] == name)["status"] == "completed"

    def step(self, name: str, fn: Callable[[], str | None]) -> None:
        entry = next(s for s in self.steps if s["name"] == name)
        entry.update(status="running", started_at=now().isoformat())
        self._save()
        try:
            detail = fn() or ""
        except Exception as exc:
            entry.update(status="failed", finished_at=now().isoformat(), detail=str(exc)[:300])
            self._save()
            raise
        entry.update(status="completed", finished_at=now().isoformat(), detail=detail)
        self._save()

    def pause(self) -> None:
        self._save(status="waiting", lease_until=None)

    def finish(self, status: str, error: str | None = None) -> None:
        for entry in self.steps:
            if entry["status"] in ("pending", "running"):
                entry["status"] = "skipped"
        # Completed: the results are in the report. Failed: a retry starts a new job. Either way, drop the text.
        self.state = {}
        self._save(status=status, error=error, finished_at=now(), lease_until=None)


def run_pipeline(job_id: str, document_id: str, owner: str, settings: Settings, router: AIRouter) -> None:
    """Run every remaining step (background-task mode)."""
    advance(job_id, settings, router)


def advance(job_id: str, settings: Settings, router: AIRouter, budget_seconds: float | None = None) -> None:
    """Run the job's remaining steps. With a budget, stop after the step that uses it up and leave the job
    'waiting' for the next call. Does nothing if another worker holds the job."""
    job = claim(job_id, LEASE_SECONDS if budget_seconds is None else CLIENT_LEASE_SECONDS)
    if job is None:
        return
    started = time.monotonic()
    tracker = JobTracker(job)
    state = tracker.state
    document_id, owner = job["document_id"], job["owner"]

    doc: dict = {}  # loaded inside the try below, so a deleted document fails the job instead of leaving it leased

    def full_text() -> str:
        return "\n\n".join(t for _, t in state["pages"])

    def file_bytes() -> bytes:
        with get_engine().connect() as conn:
            return conn.execute(
                select(document_files.c.content).where(
                    document_files.c.document_id == document_id, document_files.c.owner == owner
                )
            ).scalar_one()

    def do_extract() -> str:
        data = file_bytes()
        extracted = extract_text(doc["file_type"], data, require_text=False)
        pages = list(extracted.pages)
        notes: list[str] = []
        scans = scanned_pages(doc["file_type"], data, settings.ocr_max_pages)
        if scans:
            read = 0
            for number, images in scans:
                text, usage = router.run(
                    task="ocr",
                    owner=owner,
                    job_id=job_id,
                    images=images,
                    prompt=(
                        "Transcribe all text in these scanned page images exactly, in reading order. Keep line "
                        "breaks and table rows. Output only the transcribed text, with no commentary."
                    ),
                    local_fn=lambda: "",
                )
                text = clean_text(str(text))
                if text:
                    read += 1
                    pages = [p for p in pages if p.number != number] + [Page(number=number, text=text)]
            pages.sort(key=lambda p: p.number or 0)
            if read:
                notes.append(f"OCR read {read} scanned page(s) with {usage.model}")
        char_count = sum(len(p.text) for p in pages)
        if char_count < 20:
            raise IngestionError(NO_TEXT_MESSAGE)
        state["pages"] = [[p.number, p.text] for p in pages]
        page_count = sum(1 for p in pages if p.number) or 1
        if looks_like_injection(full_text()):
            state["warning"] = "contains text addressed to an AI model; it was treated as document content only"
            notes.append("warning: " + state["warning"])
        with get_engine().begin() as conn:
            conn.execute(
                update(documents)
                .where(documents.c.id == document_id)
                .values(char_count=char_count, page_count=page_count, status="processing")
            )
        return "; ".join([f"{char_count:,} characters from {page_count} page(s)", *notes])

    def do_index() -> str:
        pages = [Page(number=n, text=t) for n, t in state["pages"]]
        pieces = chunk_pages(pages, settings.chunk_size, settings.chunk_overlap)
        # Built inside the step so a missing optional dependency or failed model download marks the job failed.
        embedder = get_embedder(settings.embedder, settings.fastembed_model)
        vectors = embedder.embed([p.text for p in pieces])
        rows = [
            {
                "id": f"{document_id}:{p.idx}",
                "document_id": document_id,
                "owner": owner,
                "idx": p.idx,
                "page": p.page,
                "text": p.text,
                "embedding": v,
            }
            for p, v in zip(pieces, vectors)
        ]
        with get_engine().begin() as conn:
            conn.execute(delete(chunks).where(chunks.c.document_id == document_id))
            conn.execute(insert(chunks), rows)
            if has_pgvector(get_engine()):
                store_vectors(conn, rows)
        return f"{len(pieces)} chunks indexed for hybrid search"

    def do_fields() -> str:
        text = full_text()
        info, usage = router.run(
            task="extract",
            owner=owner,
            job_id=job_id,
            schema=ExtractedInfo,
            prompt=(
                "Extract the structured fields from this business document and fill every field of the schema:\n"
                "- title: a specific title, with the document number when there is one (e.g. 'Invoice INV-123').\n"
                "- dates: calendar dates only (e.g. '5 November 2026'), not durations such as '30 days'.\n"
                "- key_points: the 3-6 facts a manager most needs (totals, terms, decisions, results).\n"
                "- action_items: things someone must do, with the owner and deadline when the text gives them.\n"
                "- risks: penalties, deadlines that could be missed, liabilities, obligations or problems raised.\n"
                "Use an empty list only when the document has nothing of that kind. Quote amounts and dates exactly "
                "as written.\n\n<document>\n" + fence(text) + "\n</document>"
            ),
            local_fn=lambda: local_ai.extract(text),
        )
        state["info"] = info.model_dump()
        return f"type={info.document_type}; {len(info.key_points)} key points; {usage_note(usage)}"

    def do_checks() -> str:
        info = ExtractedInfo.model_validate(state["info"])
        type_fields, found = run_type_checks(
            info.document_type, full_text(), router, owner, job_id, today=now().date()
        )
        flag = integrity_check(bool(state.get("warning"))) if found else None
        if flag:
            found.append(flag)
        state["type_fields"] = type_fields
        state["checks"] = [c.model_dump() for c in found]
        return summarize_checks(info.document_type, found)

    def do_summary() -> str:
        text = full_text()
        summary, usage = router.run(
            task="summarize",
            owner=owner,
            job_id=job_id,
            prompt=(
                "Write a 4-6 sentence executive summary of this document for a busy manager. Plain prose, no "
                "headings. State figures and terms exactly as the document does; add no qualifiers or details it "
                "does not contain.\n\n<document>\n" + fence(text) + "\n</document>"
            ),
            local_fn=lambda: local_ai.summarize(text),
        )
        state["summary"] = str(summary)
        return f"{len(state['summary'].split())} words; {usage_note(usage)}"

    def do_insights() -> str:
        info = ExtractedInfo.model_validate(state["info"])
        # Only the compact summary and extracted fields go to the expensive model, not the full document.
        compact = f"Summary:\n{state['summary']}\n\nExtracted fields:\n{info.model_dump_json(indent=1)}"
        result, usage = router.run(
            task="insights",
            owner=owner,
            job_id=job_id,
            schema=Insights,
            prompt=(
                "From this summary and these extracted fields, write an executive summary, concrete "
                "recommendations, and open questions for the business owner.\n\n<context>\n"
                + fence(compact)
                + "\n</context>"
            ),
            local_fn=lambda: local_ai.insights(state["summary"], info),
        )
        state["insights"] = result.model_dump()
        return f"{len(result.recommendations)} recommendations; {usage_note(usage)}"

    def do_report() -> str:
        info = ExtractedInfo.model_validate(state["info"])
        insight = Insights.model_validate(state["insights"])
        if state.get("warning"):
            info.risks = [f"Prompt-injection attempt: this file {state['warning']}.", *info.risks][:12]
        checks = [Check.model_validate(c) for c in state.get("checks") or []]
        markdown = render_markdown(doc["filename"], info, state["summary"], insight, generated_at=now(), checks=checks)
        with get_engine().begin() as conn:
            conn.execute(delete(reports).where(reports.c.document_id == document_id))
            conn.execute(
                insert(reports).values(
                    id=str(uuid.uuid4()),
                    job_id=job_id,
                    document_id=document_id,
                    owner=owner,
                    document_type=info.document_type,
                    summary=state["summary"],
                    structured={
                        "fields": info.model_dump(),
                        "insights": insight.model_dump(),
                        "type_fields": state.get("type_fields") or {},
                        "checks": state.get("checks") or [],
                    },
                    markdown=markdown,
                )
            )
            conn.execute(update(documents).where(documents.c.id == document_id).values(status="ready"))
        return f"{len(markdown):,} character report"

    actions = {
        "extract_text": do_extract,
        "chunk_and_index": do_index,
        "extract_fields": do_fields,
        "run_checks": do_checks,
        "summarize": do_summary,
        "generate_insights": do_insights,
        "build_report": do_report,
    }
    try:
        with get_engine().connect() as conn:
            row = conn.execute(select(documents).where(documents.c.id == document_id)).mappings().first()
        if row is None:
            raise IngestionError("The document was deleted.")
        doc.update(row)
        ran = 0
        for name in STEPS:
            if tracker.done(name):
                continue
            if ran and budget_seconds is not None and time.monotonic() - started >= budget_seconds:
                tracker.pause()
                return
            tracker.step(name, actions[name])
            ran += 1
        tracker.finish("completed")
    except IngestionError as exc:
        _fail(tracker, document_id, str(exc))
    except Exception as exc:  # keep the worker alive and record the failure for the user
        log.exception("pipeline failed for job %s", job_id)
        _fail(tracker, document_id, f"Processing failed: {exc.__class__.__name__}")


def _fail(tracker: JobTracker, document_id: str, message: str) -> None:
    tracker.finish("failed", message)
    with get_engine().begin() as conn:
        conn.execute(update(documents).where(documents.c.id == document_id).values(status="failed"))
