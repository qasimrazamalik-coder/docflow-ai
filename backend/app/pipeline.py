"""The document workflow: a fixed sequence of steps, each tracked in the jobs table so the UI can show progress.

extract_text -> chunk_and_index -> extract_fields -> summarize -> generate_insights -> build_report
"""

import logging
import uuid
from collections.abc import Callable
from datetime import datetime, timezone

from sqlalchemy import delete, insert, select, update

from . import local_ai
from .config import Settings
from .db import chunks, document_files, documents, get_engine, jobs, reports
from .ingestion import IngestionError, chunk_pages, extract_text
from .llm import AIRouter
from .report import render_markdown
from .retrieval import get_embedder
from .schemas import ExtractedInfo, Insights

log = logging.getLogger("docflow.pipeline")

STEPS = ["extract_text", "chunk_and_index", "extract_fields", "summarize", "generate_insights", "build_report"]


def now() -> datetime:
    return datetime.now(timezone.utc)


def initial_steps() -> list[dict]:
    return [
        {"name": name, "status": "pending", "started_at": None, "finished_at": None, "detail": ""} for name in STEPS
    ]


class JobTracker:
    def __init__(self, job_id: str) -> None:
        self.job_id = job_id
        with get_engine().connect() as conn:
            self.steps: list[dict] = conn.execute(select(jobs.c.steps).where(jobs.c.id == job_id)).scalar_one()

    def _save(self, **extra) -> None:
        with get_engine().begin() as conn:
            conn.execute(update(jobs).where(jobs.c.id == self.job_id).values(steps=self.steps, **extra))

    def step(self, name: str, fn: Callable[[], str | None]) -> None:
        entry = next(s for s in self.steps if s["name"] == name)
        entry.update(status="running", started_at=now().isoformat())
        self._save(status="running")
        try:
            detail = fn() or ""
        except Exception as exc:
            entry.update(status="failed", finished_at=now().isoformat(), detail=str(exc)[:300])
            self._save()
            raise
        entry.update(status="completed", finished_at=now().isoformat(), detail=detail)
        self._save()

    def finish(self, status: str, error: str | None = None) -> None:
        for entry in self.steps:
            if entry["status"] == "pending":
                entry["status"] = "skipped"
        self._save(status=status, error=error, finished_at=now())


def run_pipeline(
    job_id: str, document_id: str, owner: str, settings: Settings, router: AIRouter
) -> None:
    tracker = JobTracker(job_id)
    state: dict = {}

    with get_engine().connect() as conn:
        doc = conn.execute(select(documents).where(documents.c.id == document_id)).mappings().one()

    def do_extract() -> str:
        with get_engine().connect() as conn:
            data = conn.execute(
                select(document_files.c.content).where(
                    document_files.c.document_id == document_id, document_files.c.owner == owner
                )
            ).scalar_one()
        extracted = extract_text(doc["file_type"], data)
        state["pages"] = extracted.pages
        state["text"] = extracted.full_text
        page_count = sum(1 for p in extracted.pages if p.number) or 1
        with get_engine().begin() as conn:
            conn.execute(
                update(documents)
                .where(documents.c.id == document_id)
                .values(char_count=extracted.char_count, page_count=page_count, status="processing")
            )
        return f"{extracted.char_count:,} characters from {page_count} page(s)"

    def do_index() -> str:
        pieces = chunk_pages(state["pages"], settings.chunk_size, settings.chunk_overlap)
        # Built inside the step so a missing optional dependency or failed model download marks the job failed.
        embedder = get_embedder(settings.embedder, settings.fastembed_model)
        vectors = embedder.embed([p.text for p in pieces])
        with get_engine().begin() as conn:
            conn.execute(delete(chunks).where(chunks.c.document_id == document_id))
            conn.execute(
                insert(chunks),
                [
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
                ],
            )
        return f"{len(pieces)} chunks indexed for hybrid search"

    def do_fields() -> str:
        text = state["text"]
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
                "as written.\n\n<document>\n" + text + "\n</document>"
            ),
            local_fn=lambda: local_ai.extract(text),
        )
        state["info"] = info
        return f"type={info.document_type}; {len(info.key_points)} key points; model={usage.model}"

    def do_summary() -> str:
        text = state["text"]
        summary, usage = router.run(
            task="summarize",
            owner=owner,
            job_id=job_id,
            prompt=(
                "Write a 4-6 sentence executive summary of this document for a busy manager. Plain prose, no "
                "headings. State figures and terms exactly as the document does; add no qualifiers or details it "
                "does not contain.\n\n<document>\n" + text + "\n</document>"
            ),
            local_fn=lambda: local_ai.summarize(text),
        )
        state["summary"] = str(summary)
        return f"{len(state['summary'].split())} words; model={usage.model}"

    def do_insights() -> str:
        info: ExtractedInfo = state["info"]
        # Only the compact summary and extracted fields go to the expensive model, not the full document.
        compact = f"Summary:\n{state['summary']}\n\nExtracted fields:\n{info.model_dump_json(indent=1)}"
        result, usage = router.run(
            task="insights",
            owner=owner,
            job_id=job_id,
            schema=Insights,
            prompt=(
                "From this summary and these extracted fields, write an executive summary, concrete "
                "recommendations, and open questions for the business owner.\n\n<context>\n" + compact + "\n</context>"
            ),
            local_fn=lambda: local_ai.insights(state["summary"], info),
        )
        state["insights"] = result
        return f"{len(result.recommendations)} recommendations; model={usage.model}"

    def do_report() -> str:
        info: ExtractedInfo = state["info"]
        insight: Insights = state["insights"]
        markdown = render_markdown(doc["filename"], info, state["summary"], insight, generated_at=now())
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
                    structured={"fields": info.model_dump(), "insights": insight.model_dump()},
                    markdown=markdown,
                )
            )
            conn.execute(update(documents).where(documents.c.id == document_id).values(status="ready"))
        return f"{len(markdown):,} character report"

    try:
        tracker.step("extract_text", do_extract)
        tracker.step("chunk_and_index", do_index)
        tracker.step("extract_fields", do_fields)
        tracker.step("summarize", do_summary)
        tracker.step("generate_insights", do_insights)
        tracker.step("build_report", do_report)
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
