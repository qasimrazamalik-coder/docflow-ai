"""Database schema and engine. SQLAlchemy Core keeps it portable between SQLite (local) and Postgres (production)."""

import logging
from datetime import datetime, timezone
from functools import lru_cache

from sqlalchemy import (
    JSON,
    Boolean,
    Column,
    DateTime,
    Float,
    ForeignKey,
    Integer,
    LargeBinary,
    MetaData,
    String,
    Table,
    Text,
    create_engine,
    event,
    inspect,
    text,
)
from sqlalchemy.engine import Engine
from sqlalchemy.exc import SQLAlchemyError

from .config import get_settings

metadata = MetaData()


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


documents = Table(
    "documents",
    metadata,
    Column("id", String(36), primary_key=True),
    Column("owner", String(255), index=True, nullable=False),
    Column("filename", String(255), nullable=False),
    Column("file_type", String(10), nullable=False),
    Column("size_bytes", Integer, nullable=False),
    Column("sha256", String(64), index=True, nullable=False),
    Column("char_count", Integer, default=0),
    Column("page_count", Integer, default=0),
    Column("status", String(20), default="queued"),
    Column("created_at", DateTime(timezone=True), default=utcnow),
)

# The original upload, kept in the database so any server instance can reprocess it (serverless hosts have no
# shared disk). Files are capped by DOCFLOW_MAX_UPLOAD_MB.
document_files = Table(
    "document_files",
    metadata,
    Column("document_id", String(36), ForeignKey("documents.id", ondelete="CASCADE"), primary_key=True),
    Column("owner", String(255), index=True, nullable=False),
    Column("content", LargeBinary, nullable=False),
)

chunks = Table(
    "chunks",
    metadata,
    Column("id", String(80), primary_key=True),
    Column("document_id", String(36), ForeignKey("documents.id", ondelete="CASCADE"), index=True),
    Column("owner", String(255), index=True, nullable=False),
    Column("idx", Integer, nullable=False),
    Column("page", Integer, nullable=True),
    Column("text", Text, nullable=False),
    Column("embedding", JSON, nullable=False),
)

jobs = Table(
    "jobs",
    metadata,
    Column("id", String(36), primary_key=True),
    Column("document_id", String(36), ForeignKey("documents.id", ondelete="CASCADE"), index=True),
    Column("owner", String(255), index=True, nullable=False),
    Column("status", String(20), default="queued"),  # queued | running | completed | failed
    Column("steps", JSON, default=list),
    Column("error", Text, nullable=True),
    Column("created_at", DateTime(timezone=True), default=utcnow),
    Column("finished_at", DateTime(timezone=True), nullable=True),
    # Results of finished steps, so a later request can resume the workflow (serverless hosts run it step by step).
    Column("state", JSON, nullable=True),
    # A worker holds the job until this time; a crashed worker's job can be picked up again after it passes.
    Column("lease_until", DateTime(timezone=True), nullable=True),
)

reports = Table(
    "reports",
    metadata,
    Column("id", String(36), primary_key=True),
    Column("job_id", String(36), ForeignKey("jobs.id", ondelete="CASCADE"), index=True),
    Column("document_id", String(36), ForeignKey("documents.id", ondelete="CASCADE"), index=True),
    Column("owner", String(255), index=True, nullable=False),
    Column("document_type", String(60)),
    Column("summary", Text),
    Column("structured", JSON),
    Column("markdown", Text),
    Column("created_at", DateTime(timezone=True), default=utcnow),
)

usage_events = Table(
    "usage_events",
    metadata,
    Column("id", Integer, primary_key=True, autoincrement=True),
    Column("owner", String(255), index=True, nullable=False),
    Column("job_id", String(36), nullable=True),
    Column("operation", String(40), nullable=False),
    Column("tier", String(10), nullable=False),
    Column("model", String(120), nullable=False),
    Column("prompt_tokens", Integer, default=0),
    Column("completion_tokens", Integer, default=0),
    Column("cost_usd", Float, default=0.0),
    Column("cached", Boolean, default=False),
    Column("created_at", DateTime(timezone=True), default=utcnow),
)

qa_history = Table(
    "qa_history",
    metadata,
    Column("id", String(36), primary_key=True),
    Column("owner", String(255), index=True, nullable=False),
    Column("question", Text, nullable=False),
    Column("answer", Text, nullable=False),
    Column("sources", JSON, default=list),
    Column("document_ids", JSON, default=list),
    Column("thread_id", String(36), nullable=True, index=True),
    Column("created_at", DateTime(timezone=True), default=utcnow),
)

app_settings = Table(
    "app_settings",
    metadata,
    Column("key", String(60), primary_key=True),
    Column("value", JSON, nullable=False),
    Column("updated_by", String(255), nullable=True),
    Column("updated_at", DateTime(timezone=True), default=utcnow, onupdate=utcnow),
)


# AI results shared by every server process, so a repeated prompt is free even after a cold start.
llm_cache = Table(
    "llm_cache",
    metadata,
    Column("key", String(64), primary_key=True),
    Column("value", JSON, nullable=False),
    Column("expires_at", DateTime(timezone=True), nullable=False, index=True),
)

# Fixed-window request counters shared by every server process (an in-memory limiter resets on each cold start).
rate_limits = Table(
    "rate_limits",
    metadata,
    Column("key", String(300), primary_key=True),
    Column("window_start", Integer, primary_key=True),
    Column("count", Integer, nullable=False, default=0),
)

# Columns added after the first release. create_all() does not alter existing tables, so they are added here.
_ADDED_COLUMNS = {
    "jobs": {"state": "JSON", "lease_until": "TIMESTAMP WITH TIME ZONE"},
    "qa_history": {"thread_id": "VARCHAR(36)"},
}


def _add_missing_columns(engine: Engine) -> None:
    existing = inspect(engine)
    postgres = engine.dialect.name == "postgresql"
    for table, columns in _ADDED_COLUMNS.items():
        present = {c["name"] for c in existing.get_columns(table)}
        for name, ddl_type in columns.items():
            if name not in present:
                if not postgres:
                    ddl_type = ddl_type.replace(" WITH TIME ZONE", "")
                # IF NOT EXISTS: two serverless instances may cold-start against the same old database at once.
                guard = "IF NOT EXISTS " if postgres else ""
                with engine.begin() as conn:
                    conn.execute(text(f"ALTER TABLE {table} ADD COLUMN {guard}{name} {ddl_type}"))
    with engine.begin() as conn:  # create_all() skips indexes of tables that already existed
        conn.execute(text("CREATE INDEX IF NOT EXISTS ix_qa_history_thread_id ON qa_history (thread_id)"))


def _postgres_search_setup(engine: Engine) -> bool:
    """Full-text index on chunks, plus a pgvector column when the extension can be enabled. Returns True when
    pgvector is available. Checks the catalog first, so a warm database takes no DDL locks on cold starts."""
    log = logging.getLogger("docflow.db")
    with engine.connect() as conn:
        has_index = conn.execute(text("SELECT 1 FROM pg_indexes WHERE indexname = 'chunks_fts'")).first() is not None
        vec_type = conn.execute(
            text(
                "SELECT udt_name FROM information_schema.columns "
                "WHERE table_name = 'chunks' AND column_name = 'embedding_vec'"
            )
        ).scalar()
    if not has_index:
        try:
            with engine.begin() as conn:
                conn.execute(
                    text("CREATE INDEX IF NOT EXISTS chunks_fts ON chunks USING gin (to_tsvector('english', text))")
                )
        except SQLAlchemyError as exc:  # search still works without the index, only slower
            log.warning("could not create the full-text index: %s", exc)
    if vec_type == "vector":
        return True
    try:
        with engine.begin() as conn:
            conn.execute(text("CREATE EXTENSION IF NOT EXISTS vector"))
            conn.execute(text("ALTER TABLE chunks ADD COLUMN IF NOT EXISTS embedding_vec vector"))
        return True
    except SQLAlchemyError as exc:  # extension not installed or no permission: keyword prefilter only
        log.info("pgvector unavailable, using full-text prefilter only: %s", exc)
        return False


@lru_cache
def get_engine() -> Engine:
    url = get_settings().resolved_database_url
    if url.startswith("sqlite"):
        connect_args: dict = {"check_same_thread": False}
    else:
        # Supabase's transaction pooler (port 6543) cannot use server-side prepared statements.
        connect_args = {"prepare_threshold": None} if url.startswith("postgresql+psycopg") else {}
    engine = create_engine(url, connect_args=connect_args, pool_pre_ping=True, future=True)
    if url.startswith("sqlite"):

        @event.listens_for(engine, "connect")
        def _enable_sqlite_fk(dbapi_connection, _record):  # pragma: no cover - driver hook
            cursor = dbapi_connection.cursor()
            cursor.execute("PRAGMA foreign_keys=ON")
            cursor.execute("PRAGMA journal_mode=WAL")
            cursor.close()

    metadata.create_all(engine)
    _add_missing_columns(engine)
    if engine.dialect.name == "postgresql":
        _pgvector[id(engine)] = _postgres_search_setup(engine)
    return engine


_pgvector: dict[int, bool] = {}


def has_pgvector(engine: Engine) -> bool:
    return _pgvector.get(id(engine), False)
