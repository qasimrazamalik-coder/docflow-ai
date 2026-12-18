"""DocFlow AI HTTP API."""

import hashlib
import json
import logging
import re
import time
import uuid
from functools import lru_cache
from typing import Annotated, Literal

from fastapi import BackgroundTasks, Depends, FastAPI, File, HTTPException, Request, UploadFile, status
from fastapi.middleware.cors import CORSMiddleware
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import JSONResponse, PlainTextResponse, Response, StreamingResponse
from sqlalchemy import case, delete, desc, func, insert, select, update

from . import llm_settings, local_ai
from .compare import compare_prompt, local_compare
from .config import Settings, get_settings
from .db import (
    chunks,
    document_files,
    documents,
    get_engine,
    has_pgvector,
    jobs,
    qa_history,
    reports,
    usage_events,
)
from .ingestion import IngestionError, detect_type, safe_filename
from .llm import AIRouter, OpenAICompatibleClient, ProviderError, Usage, fence
from .pipeline import advance, initial_steps, now, run_pipeline
from .report import render_docx, render_pdf
from .retrieval import IndexedChunk, best_sentence, best_snippet, candidate_ids, get_embedder, hybrid_search, query_vector
from .schemas import (
    AnswerResponse,
    Check,
    Citation,
    CompareRequest,
    Comparison,
    DocumentOut,
    ExtractedInfo,
    Insights,
    JobOut,
    LLMSettingsIn,
    LoginRequest,
    Passage,
    QuestionRequest,
    ReportOut,
    TokenResponse,
)
from .security import CurrentUser, QuestionUser, RateLimitedUser, UploadUser, authenticate, create_token, limiter

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
log = logging.getLogger("docflow.api")

settings = get_settings()
app = FastAPI(
    title="DocFlow AI",
    version="1.0.0",
    description="AI-powered business document processing, RAG question answering and report automation.",
)
app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.cors_origin_list,
    allow_credentials=False,
    allow_methods=["GET", "POST", "PUT", "DELETE"],
    allow_headers=["Authorization", "Content-Type"],
)


@app.middleware("http")
async def security_headers(request: Request, call_next):
    response = await call_next(request)
    response.headers["X-Content-Type-Options"] = "nosniff"
    response.headers["X-Frame-Options"] = "DENY"
    response.headers["Referrer-Policy"] = "no-referrer"
    return response


@app.exception_handler(Exception)
async def unhandled(request: Request, exc: Exception):  # pragma: no cover - safety net
    log.exception("unhandled error on %s", request.url.path)
    return JSONResponse(status_code=500, content={"detail": "Internal server error"})


@lru_cache
def get_router() -> AIRouter:
    return AIRouter(llm_settings.effective_settings(get_settings()))


_router_stamp: dict[str, object] = {"value": object()}  # sentinel: never equal to a real stamp


def current_router() -> AIRouter:
    """The process-wide router, reloaded when the saved AI settings change. Serverless hosts run several processes,
    and a change saved through one of them must reach the others."""
    router = get_router()
    stamp = llm_settings.saved_stamp()
    if stamp != _router_stamp["value"]:
        router.apply(llm_settings.effective_settings(get_settings()))
        _router_stamp["value"] = stamp
    return router


Router = Annotated[AIRouter, Depends(current_router)]
SettingsDep = Annotated[Settings, Depends(get_settings)]


# ---- helpers ------------------------------------------------------------------------------------------------------


# Every job column except `state`, which holds the document text while a job runs and is never sent to the browser.
JOB_COLUMNS = [c for c in jobs.c if c.name != "state"]


def _job_out(row, report_id: str | None = None) -> JobOut:
    return JobOut(
        id=row["id"],
        document_id=row["document_id"],
        status=row["status"],
        steps=row["steps"] or [],
        error=row["error"],
        created_at=row["created_at"],
        finished_at=row["finished_at"],
        report_id=report_id,
    )


def _owned_document(conn, document_id: str, owner: str):
    row = (
        conn.execute(select(documents).where(documents.c.id == document_id, documents.c.owner == owner))
        .mappings()
        .first()
    )
    if not row:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Document not found")
    return row


def _document_out(conn, row) -> DocumentOut:
    job = (
        conn.execute(select(*JOB_COLUMNS).where(jobs.c.document_id == row["id"]).order_by(desc(jobs.c.created_at)).limit(1))
        .mappings()
        .first()
    )
    report_id = conn.execute(select(reports.c.id).where(reports.c.document_id == row["id"])).scalar()
    return DocumentOut(
        id=row["id"],
        filename=row["filename"],
        file_type=row["file_type"],
        size_bytes=row["size_bytes"],
        char_count=row["char_count"] or 0,
        page_count=row["page_count"] or 0,
        status=row["status"],
        created_at=row["created_at"],
        latest_job=_job_out(job, report_id) if job else None,
        report_id=report_id,
    )


# ---- system & auth ------------------------------------------------------------------------------------------------


@app.get("/api/health", tags=["system"])
def health(router: Router) -> dict:
    cfg = router.settings
    return {
        "status": "ok",
        "llm_provider": cfg.llm_provider,
        "fast_model": router.model_for("fast"),
        "smart_model": router.model_for("smart"),
        # "client": the browser drives the workflow through /api/jobs/{id}/advance (serverless hosting).
        "worker": "client" if cfg.inline_pipeline else "server",
        "ocr": bool(router.remote and cfg.llm_vision_model),
        "redact_pii": cfg.redact_pii,
    }


@app.post("/api/auth/login", response_model=TokenResponse, tags=["auth"])
def login(body: LoginRequest, request: Request, cfg: SettingsDep) -> TokenResponse:
    limiter.check(f"login:{request.client.host if request.client else 'unknown'}", cfg.login_attempts_per_minute)
    user = authenticate(body.email, body.password, cfg)
    if not user:
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Incorrect email or password")
    return TokenResponse(access_token=create_token(user, cfg), email=user["email"], role=user["role"])


@app.get("/api/auth/me", tags=["auth"])
def me(user: CurrentUser) -> dict:
    return user


# ---- admin: LLM provider settings ---------------------------------------------------------------------------------


def require_admin(user: RateLimitedUser) -> dict[str, str]:
    if user["role"] != "admin":
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Admins only")
    return user


def require_settings_editor(user: RateLimitedUser, cfg: SettingsDep) -> dict[str, str]:
    if not cfg.can_edit_llm_settings(user["email"], user["role"]):
        raise HTTPException(
            status.HTTP_403_FORBIDDEN,
            "This account can view but not change AI settings. Add it to DOCFLOW_LLM_SETTINGS_EDITORS on the server.",
        )
    return user


AdminUser = Annotated[dict[str, str], Depends(require_admin)]
SettingsEditor = Annotated[dict[str, str], Depends(require_settings_editor)]


def _candidate(body: LLMSettingsIn, cfg: Settings):
    try:
        return llm_settings.candidate(
            cfg,
            llm_settings.load_saved(),
            body.provider,
            body.base_url,
            body.fast_model,
            body.smart_model,
            body.api_key,
            body.clear_key,
        )
    except llm_settings.SettingsError as exc:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, str(exc)) from exc


@app.get("/api/admin/llm", tags=["admin"])
def get_llm_settings(admin: AdminUser, cfg: SettingsDep) -> dict:
    return {**llm_settings.describe(cfg), "editable": cfg.can_edit_llm_settings(admin["email"], admin["role"])}


@app.put("/api/admin/llm", tags=["admin"])
def save_llm_settings(body: LLMSettingsIn, admin: SettingsEditor, cfg: SettingsDep, router: Router) -> dict:
    value, effective = _candidate(body, cfg)
    llm_settings.store(value, admin["email"])
    router.apply(effective)
    log.info(
        "LLM provider set to %s (host %s) by %s", body.provider, llm_settings.base_url_host(value), admin["email"]
    )
    return {**llm_settings.describe(cfg, value), "editable": True}


@app.post("/api/admin/llm/test", tags=["admin"])
def test_llm_settings(body: LLMSettingsIn, _: SettingsEditor, cfg: SettingsDep) -> dict:
    """Try a configuration without saving it: list models, then send a one-word prompt to the fast model."""
    _, effective = _candidate(body, cfg)
    if effective.llm_provider != "openai_compatible":
        return {"ok": True, "message": "The offline engine needs no connection.", "models": []}
    client = OpenAICompatibleClient(effective.model_copy(update={"llm_timeout_seconds": 20.0}))
    models: list[str] = []
    try:
        models = client.list_models()
    except (ProviderError, ValueError):
        pass
    started = time.perf_counter()
    try:
        _, pin, pout = client.chat(effective.llm_fast_model, "Reply with the single word OK.", "ping", False, 5)
    except (ProviderError, KeyError, ValueError) as exc:
        hint = " Check the API key." if "401" in str(exc) or "403" in str(exc) else ""
        return {"ok": False, "message": f"Connection failed: {exc}.{hint}", "models": models}
    latency = round((time.perf_counter() - started) * 1000)
    return {
        "ok": True,
        "message": f"Connected. {effective.llm_fast_model} replied in {latency} ms ({pin + pout} tokens).",
        "models": models,
    }


# ---- documents & workflow -----------------------------------------------------------------------------------------


@app.post("/api/documents", response_model=DocumentOut, status_code=201, tags=["documents"])
async def upload_document(
    background: BackgroundTasks, user: UploadUser, cfg: SettingsDep, router: Router, file: UploadFile = File(...)
) -> DocumentOut:
    max_bytes = cfg.max_upload_mb * 1024 * 1024
    data = await file.read(max_bytes + 1)
    if len(data) > max_bytes:
        raise HTTPException(
            status.HTTP_413_REQUEST_ENTITY_TOO_LARGE, f"Files must be {cfg.max_upload_mb} MB or smaller"
        )
    filename = safe_filename(file.filename or "document.txt")
    try:
        file_type = detect_type(filename, data)
    except IngestionError as exc:
        raise HTTPException(status.HTTP_415_UNSUPPORTED_MEDIA_TYPE, str(exc)) from exc

    owner = user["email"]
    with get_engine().connect() as conn:
        count = conn.execute(select(func.count()).select_from(documents).where(documents.c.owner == owner)).scalar_one()
    if count >= cfg.max_documents_per_user:
        raise HTTPException(status.HTTP_409_CONFLICT, "Document limit reached. Delete old documents first.")

    document_id, job_id = str(uuid.uuid4()), str(uuid.uuid4())
    with get_engine().begin() as conn:
        conn.execute(
            insert(documents).values(
                id=document_id,
                owner=owner,
                filename=filename,
                file_type=file_type,
                size_bytes=len(data),
                sha256=hashlib.sha256(data).hexdigest(),
                status="queued",
            )
        )
        conn.execute(insert(document_files).values(document_id=document_id, owner=owner, content=data))
        conn.execute(
            insert(jobs).values(id=job_id, document_id=document_id, owner=owner, status="queued", steps=initial_steps())
        )

    if not cfg.inline_pipeline:
        background.add_task(run_pipeline, job_id, document_id, owner, cfg, router)
    with get_engine().connect() as conn:
        row = conn.execute(select(documents).where(documents.c.id == document_id)).mappings().one()
        return _document_out(conn, row)


@app.get("/api/documents", response_model=list[DocumentOut], tags=["documents"])
def list_documents(user: CurrentUser) -> list[DocumentOut]:
    with get_engine().connect() as conn:
        rows = (
            conn.execute(
                select(documents).where(documents.c.owner == user["email"]).order_by(desc(documents.c.created_at))
            )
            .mappings()
            .all()
        )
        return [_document_out(conn, row) for row in rows]


@app.get("/api/documents/{document_id}", response_model=DocumentOut, tags=["documents"])
def get_document(document_id: str, user: CurrentUser) -> DocumentOut:
    with get_engine().connect() as conn:
        return _document_out(conn, _owned_document(conn, document_id, user["email"]))


@app.get("/api/documents/{document_id}/chunks/{idx}", response_model=Passage, tags=["documents"])
def get_passage(document_id: str, idx: int, user: CurrentUser) -> Passage:
    """The full passage behind a citation. A chunk of another user's document answers exactly like a missing one."""
    owned = (chunks.c.document_id == document_id, chunks.c.owner == user["email"])
    with get_engine().connect() as conn:
        row = (
            conn.execute(
                select(chunks.c.idx, chunks.c.page, chunks.c.text, documents.c.filename)
                .join(documents, documents.c.id == chunks.c.document_id)
                .where(*owned, chunks.c.idx == idx)
            )
            .mappings()
            .first()
        )
        if not row:
            raise HTTPException(status.HTTP_404_NOT_FOUND, "Passage not found")
        total = conn.execute(select(func.count()).select_from(chunks).where(*owned)).scalar_one()
    # The pipeline numbers a document's chunks 0..total-1 without gaps.
    return Passage(
        document_id=document_id,
        filename=row["filename"],
        page=row["page"],
        idx=row["idx"],
        text=row["text"],
        prev_idx=idx - 1 if idx > 0 else None,
        next_idx=idx + 1 if idx < total - 1 else None,
        total=total,
    )


@app.post("/api/documents/{document_id}/reprocess", response_model=JobOut, tags=["documents"])
def reprocess(
    document_id: str, background: BackgroundTasks, user: RateLimitedUser, cfg: SettingsDep, router: Router
) -> JobOut:
    with get_engine().begin() as conn:
        _owned_document(conn, document_id, user["email"])
        active = (jobs.c.document_id == document_id) & (
            jobs.c.status.in_(("queued", "waiting")) | ((jobs.c.status == "running") & (jobs.c.lease_until < now()))
        )
        busy = conn.execute(
            select(jobs.c.id).where(
                jobs.c.document_id == document_id, jobs.c.status == "running", jobs.c.lease_until >= now()
            )
        ).first()
        if busy:
            raise HTTPException(status.HTTP_409_CONFLICT, "This document is being processed. Try again when it finishes.")
        # A queued, paused or abandoned run is replaced by the new one, so two runs never write the same chunks.
        conn.execute(update(jobs).where(active).values(status="skipped", state=None, lease_until=None, finished_at=now()))
        job_id = str(uuid.uuid4())
        conn.execute(
            insert(jobs).values(
                id=job_id, document_id=document_id, owner=user["email"], status="queued", steps=initial_steps()
            )
        )
        job = conn.execute(select(*JOB_COLUMNS).where(jobs.c.id == job_id)).mappings().one()
    if not cfg.inline_pipeline:
        background.add_task(run_pipeline, job_id, document_id, user["email"], cfg, router)
    return _job_out(job)


@app.delete("/api/documents/{document_id}", status_code=204, tags=["documents"])
def delete_document(document_id: str, user: CurrentUser) -> None:
    with get_engine().begin() as conn:
        _owned_document(conn, document_id, user["email"])
        for table in (chunks, reports, jobs, document_files):
            conn.execute(delete(table).where(table.c.document_id == document_id))
        conn.execute(delete(documents).where(documents.c.id == document_id))


@app.get("/api/jobs", response_model=list[JobOut], tags=["workflow"])
def list_jobs(user: CurrentUser, limit: int = 50) -> list[JobOut]:
    with get_engine().connect() as conn:
        rows = (
            conn.execute(
                select(*JOB_COLUMNS)
                .where(jobs.c.owner == user["email"])
                .order_by(desc(jobs.c.created_at))
                .limit(min(limit, 200))
            )
            .mappings()
            .all()
        )
        report_ids = dict(
            conn.execute(select(reports.c.job_id, reports.c.id).where(reports.c.owner == user["email"])).all()
        )
    return [_job_out(r, report_ids.get(r["id"])) for r in rows]


@app.post("/api/jobs/{job_id}/advance", response_model=JobOut, tags=["workflow"])
async def advance_job(job_id: str, user: RateLimitedUser, cfg: SettingsDep, router: Router) -> JobOut:
    """Run the job's next steps (serverless mode). Each call works for about DOCFLOW_STEP_BUDGET_SECONDS, then the
    browser calls again. In server mode the steps run in the background and this only reports progress."""
    await run_in_threadpool(get_job, job_id, user)  # 404 unless the job is the user's
    if cfg.inline_pipeline:
        await run_in_threadpool(advance, job_id, cfg, router, cfg.step_budget_seconds)
    return await run_in_threadpool(get_job, job_id, user)


@app.get("/api/jobs/{job_id}", response_model=JobOut, tags=["workflow"])
def get_job(job_id: str, user: CurrentUser) -> JobOut:
    with get_engine().connect() as conn:
        row = conn.execute(select(*JOB_COLUMNS).where(jobs.c.id == job_id, jobs.c.owner == user["email"])).mappings().first()
        if not row:
            raise HTTPException(status.HTTP_404_NOT_FOUND, "Job not found")
        report_id = conn.execute(select(reports.c.id).where(reports.c.job_id == job_id)).scalar()
    return _job_out(row, report_id)


# ---- reports ------------------------------------------------------------------------------------------------------


def _report_row(conn, report_id: str, owner: str):
    row = (
        conn.execute(
            select(reports, documents.c.filename)
            .join(documents, documents.c.id == reports.c.document_id)
            .where(reports.c.id == report_id, reports.c.owner == owner)
        )
        .mappings()
        .first()
    )
    if not row:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Report not found")
    return row


@app.get("/api/reports/{report_id}", response_model=ReportOut, tags=["reports"])
def get_report(report_id: str, user: CurrentUser) -> ReportOut:
    with get_engine().connect() as conn:
        row = _report_row(conn, report_id, user["email"])
    return ReportOut(**{k: row[k] for k in ReportOut.model_fields})


@app.get("/api/reports/{report_id}/download", tags=["reports"])
def download_report(report_id: str, user: CurrentUser, format: Literal["md", "json", "pdf", "docx"] = "md"):
    with get_engine().connect() as conn:
        row = _report_row(conn, report_id, user["email"])
    stem = row["filename"].rsplit(".", 1)[0]
    if format in ("pdf", "docx"):
        structured = row["structured"] or {}
        render, media = (
            (render_pdf, "application/pdf")
            if format == "pdf"
            else (render_docx, "application/vnd.openxmlformats-officedocument.wordprocessingml.document")
        )
        content = render(
            row["filename"],
            ExtractedInfo.model_validate(structured.get("fields") or {}),
            row["summary"] or "",
            Insights.model_validate(structured.get("insights") or {}),
            row["created_at"],
            checks=[Check.model_validate(c) for c in structured.get("checks") or []],
        )
        disposition = f'attachment; filename="{stem}-report.{format}"'
        return Response(content, media_type=media, headers={"Content-Disposition": disposition})
    if format == "json":
        payload = {
            "document": row["filename"],
            "document_type": row["document_type"],
            "summary": row["summary"],
            **row["structured"],
        }
        return JSONResponse(payload, headers={"Content-Disposition": f'attachment; filename="{stem}-report.json"'})
    return PlainTextResponse(
        row["markdown"],
        media_type="text/markdown",
        headers={"Content-Disposition": f'attachment; filename="{stem}-report.md"'},
    )


# ---- question answering -------------------------------------------------------------------------------------------


_DECLINES = ("the selected documents do not answer", "i could not find this in the selected documents")


def cited_only(citations: list[Citation], answer: str) -> list[Citation]:
    """Keep the passages the answer cites as [n]; none when it declines; all when it cites nothing."""
    refs: set[int] = set()
    for group in re.findall(r"\[(\d+(?:\s*[,\u2013-]\s*\d+)*)\]", answer):
        for part in group.split(","):
            ends = [int(n) for n in re.findall(r"\d+", part)]
            refs.update(range(ends[0], ends[-1] + 1) if 0 <= ends[-1] - ends[0] < 50 else ends)
    refs &= {c.ref for c in citations}
    if refs:
        return [c for c in citations if c.ref in refs]
    if answer.strip().lower().startswith(_DECLINES):
        return []
    return citations


def _retrieve(body: QuestionRequest, owner: str, cfg: Settings) -> tuple[list[Citation], list[str]]:
    """Find the passages for a question. A follow-up also searches with the previous question, so 'what about the
    penalty?' still finds the contract it refers to."""
    search_text = body.question
    if body.history:
        search_text = f"{body.history[-1].question} {body.question}"
    embedder = get_embedder(cfg.embedder, cfg.fastembed_model)
    query = (
        select(chunks, documents.c.filename)
        .join(documents, documents.c.id == chunks.c.document_id)
        .where(chunks.c.owner == owner)
    )
    if body.document_ids:
        query = query.where(chunks.c.document_id.in_(body.document_ids))
    engine = get_engine()
    with engine.connect() as conn:
        if engine.dialect.name == "postgresql":
            # Let the database pick candidates instead of loading every chunk the user owns.
            ids = candidate_ids(
                conn,
                owner,
                search_text,
                query_vector(embedder, search_text),
                body.document_ids,
                vectors=has_pgvector(engine),
            )
            if ids:
                query = query.where(chunks.c.id.in_(ids))
        rows = conn.execute(query).mappings().all()
    if not rows:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "No processed documents to search. Upload a document first.")

    indexed = [
        IndexedChunk(
            id=r["id"],
            document_id=r["document_id"],
            filename=r["filename"],
            idx=r["idx"],
            page=r["page"],
            text=r["text"],
            embedding=r["embedding"],
        )
        for r in rows
    ]
    hits = hybrid_search(search_text, indexed, embedder, k=cfg.retrieval_k)
    citations = [
        Citation(
            ref=i + 1,
            document_id=h.chunk.document_id,
            filename=h.chunk.filename,
            page=h.chunk.page,
            chunk=h.chunk.idx,
            score=h.score,
            snippet=best_snippet(h.chunk.text, body.question),
            sentence=best_sentence(h.chunk.text, body.question),
        )
        for i, h in enumerate(hits)
    ]
    return citations, [h.chunk.text for h in hits]


def _answer_prompt(body: QuestionRequest, citations: list[Citation], contexts: list[str]) -> str:
    context_block = "\n\n".join(
        f"[{c.ref}] {c.filename}{f', page {c.page}' if c.page else ''}\n{fence(text)}"
        for c, text in zip(citations, contexts)
    )
    conversation = ""
    if body.history:
        turns = "\n\n".join(f"User: {fence(t.question)}\nAssistant: {fence(t.answer)}" for t in body.history[-4:])
        conversation = (
            "Earlier turns of this conversation, for resolving references such as 'it' or 'that clause' only "
            f"(facts must still come from the context):\n<conversation>\n{turns}\n</conversation>\n\n"
        )
    return (
        "Answer the question using only the numbered context passages. Cite every claim with its passage "
        "number in square brackets, like [1]. If the context does not contain the answer, reply only: \"The selected "
        "documents do not answer this question.\"\n\n"
        f"{conversation}<context>\n{context_block}\n</context>\n\nQuestion: {fence(body.question)}"
    )


def _is_analytical(question: str) -> bool:
    """Short, factual questions go to the fast model; analytical ones to the smart model."""
    return len(question) > 140 or any(
        w in question.lower() for w in ("compare", "why", "analy", "recommend", "risk", "explain", "evaluate")
    )


def _save_answer(
    body: QuestionRequest, owner: str, answer: str, citations: list[Citation], usage: Usage
) -> AnswerResponse:
    citations = cited_only(citations, answer)
    qa_id = str(uuid.uuid4())
    thread_id = body.thread_id or qa_id
    with get_engine().begin() as conn:
        conn.execute(
            insert(qa_history).values(
                id=qa_id,
                owner=owner,
                question=body.question,
                answer=answer,
                sources=[c.model_dump() for c in citations],
                document_ids=body.document_ids,
                thread_id=thread_id,
            )
        )
    return AnswerResponse(
        id=qa_id,
        thread_id=thread_id,
        question=body.question,
        answer=answer,
        citations=citations,
        model=usage.model,
        tier=usage.tier,
        cached=usage.cached,
        tokens=usage.total_tokens,
        cost_usd=usage.cost_usd,
    )


@app.post("/api/qa", response_model=AnswerResponse, tags=["qa"])
def ask(body: QuestionRequest, user: QuestionUser, cfg: SettingsDep, router: Router) -> AnswerResponse:
    owner = user["email"]
    citations, contexts = _retrieve(body, owner, cfg)
    answer_text, usage = router.run(
        task="answer",
        owner=owner,
        prefer="smart" if _is_analytical(body.question) else "fast",
        prompt=_answer_prompt(body, citations, contexts),
        local_fn=lambda: local_ai.answer(body.question, contexts),
    )
    return _save_answer(body, owner, str(answer_text), citations, usage)


def _sse(event: str, data: object) -> str:
    return f"event: {event}\ndata: {json.dumps(data, default=str)}\n\n"


@app.post("/api/qa/stream", tags=["qa"])
def ask_stream(body: QuestionRequest, user: QuestionUser, cfg: SettingsDep, router: Router) -> StreamingResponse:
    """The same answer as /api/qa, sent as server-sent events: 'delta' events carry text as the model writes it, and
    one 'done' event carries the saved answer with its cited sources."""
    owner = user["email"]
    citations, contexts = _retrieve(body, owner, cfg)
    prompt = _answer_prompt(body, citations, contexts)

    def events():
        try:
            for kind, payload in router.stream(
                task="answer",
                owner=owner,
                prefer="smart" if _is_analytical(body.question) else "fast",
                prompt=prompt,
                local_fn=lambda: local_ai.answer(body.question, contexts),
            ):
                if kind == "delta":
                    yield _sse("delta", {"text": payload})
                else:
                    answer, usage = payload
                    yield _sse("done", _save_answer(body, owner, answer, citations, usage).model_dump(mode="json"))
        except Exception:  # the response has started, so report the failure inside the stream
            log.exception("streamed answer failed")
            yield _sse("error", {"detail": "The answer could not be completed. Please try again."})

    # X-Accel-Buffering stops proxies from holding the stream until it ends.
    return StreamingResponse(
        events(), media_type="text/event-stream", headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"}
    )


@app.get("/api/qa/history", tags=["qa"])
def qa_log(user: CurrentUser, limit: int = 30) -> list[dict]:
    with get_engine().connect() as conn:
        rows = (
            conn.execute(
                select(qa_history)
                .where(qa_history.c.owner == user["email"])
                .order_by(desc(qa_history.c.created_at))
                .limit(min(limit, 100))
            )
            .mappings()
            .all()
        )
    return [dict(r) for r in rows]


# ---- comparison ---------------------------------------------------------------------------------------------------


@app.post("/api/compare", response_model=Comparison, tags=["reports"])
def compare_documents(body: CompareRequest, user: QuestionUser, router: Router) -> Comparison:
    if body.document_a == body.document_b:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "Choose two different documents.")
    owner = user["email"]
    sides = []
    with get_engine().connect() as conn:
        for document_id in (body.document_a, body.document_b):
            doc = _owned_document(conn, document_id, owner)
            row = (
                conn.execute(
                    select(reports.c.summary, reports.c.structured).where(
                        reports.c.document_id == document_id, reports.c.owner == owner
                    )
                )
                .mappings()
                .first()
            )
            if not row:
                raise HTTPException(status.HTTP_409_CONFLICT, f"{doc['filename']} has no report yet.")
            fields = ExtractedInfo.model_validate((row["structured"] or {}).get("fields") or {})
            sides.append((doc["filename"], row["summary"] or "", fields))
    (name_a, summary_a, info_a), (name_b, summary_b, info_b) = sides
    result, _ = router.run(
        task="compare",
        owner=owner,
        schema=Comparison,
        prompt=compare_prompt(name_a, summary_a, info_a, name_b, summary_b, info_b),
        local_fn=lambda: local_compare(name_a, info_a, name_b, info_b),
    )
    return result


# ---- usage & cost -------------------------------------------------------------------------------------------------


@app.get("/api/usage", tags=["usage"])
def usage_summary(user: CurrentUser, cfg: SettingsDep, router: Router) -> dict:
    owner = user["email"]
    with get_engine().connect() as conn:
        by_model = (
            conn.execute(
                select(
                    usage_events.c.operation,
                    usage_events.c.tier,
                    usage_events.c.model,
                    func.count().label("calls"),
                    func.sum(usage_events.c.prompt_tokens).label("prompt_tokens"),
                    func.sum(usage_events.c.completion_tokens).label("completion_tokens"),
                    func.sum(usage_events.c.cost_usd).label("cost_usd"),
                    func.sum(case((usage_events.c.cached.is_(True), 1), else_=0)).label("cache_hits"),
                )
                .where(usage_events.c.owner == owner)
                .group_by(usage_events.c.operation, usage_events.c.tier, usage_events.c.model)
            )
            .mappings()
            .all()
        )
    used_today = router.tokens_used_today(owner)
    rows = [
        {**dict(r), "cost_usd": round(r["cost_usd"] or 0.0, 6), "cache_hits": int(r["cache_hits"] or 0)}
        for r in by_model
    ]
    return {
        "by_operation": rows,
        "totals": {
            "calls": sum(r["calls"] for r in rows),
            "tokens": sum((r["prompt_tokens"] or 0) + (r["completion_tokens"] or 0) for r in rows),
            "cost_usd": round(sum(r["cost_usd"] for r in rows), 6),
            "cache_hits": sum(r["cache_hits"] for r in rows),
        },
        "budget": {
            "daily_token_budget": cfg.user_daily_token_budget,
            "used_last_24h": used_today,
            "remaining": max(0, cfg.user_daily_token_budget - used_today),
        },
        "policy": {
            "provider": router.settings.llm_provider,
            "fast_model": router.model_for("fast"),
            "smart_model": router.model_for("smart"),
            "routing": {
                "extract": "fast",
                "summarize": "fast",
                "insights": "smart (receives summary + fields only, not the full document)",
                "answer": "fast for factual questions, smart for analytical ones",
                "compare": "smart (receives both reports' summaries + fields only)",
                "ocr": f"vision ({router.model_for('vision')}) for scanned pages and images",
            },
            "redact_pii": router.settings.redact_pii,
        },
    }
