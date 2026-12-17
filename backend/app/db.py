"""Database schema and engine. SQLAlchemy Core keeps it portable between SQLite (local) and Postgres (production)."""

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
)
from sqlalchemy.engine import Engine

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
    return engine
