"""Application settings, loaded from environment variables prefixed with DOCFLOW_."""

from functools import lru_cache
from pathlib import Path

from pydantic_settings import BaseSettings, SettingsConfigDict

INSECURE_DEFAULT_SECRET = "dev-only-change-me"
DEFAULT_DEMO_USERS = "demo@docflow.ai:demo12345:admin,viewer@docflow.ai:viewer12345:user"


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_prefix="DOCFLOW_", env_file=".env", extra="ignore")

    app_name: str = "DocFlow AI"
    environment: str = "development"  # development | production
    data_dir: Path = Path("data")
    database_url: str = ""  # defaults to SQLite inside data_dir; set a postgresql+psycopg:// URL for Postgres

    # Auth (demo accounts; replace with a real identity provider in production)
    jwt_secret: str = INSECURE_DEFAULT_SECRET
    access_token_minutes: int = 240
    demo_users: str = DEFAULT_DEMO_USERS

    # Uploads
    max_upload_mb: int = 15
    max_documents_per_user: int = 200
    # Serverless hosts (Vercel) may stop the process once a response is sent, so background tasks are unsafe there.
    # With this on, the browser drives the workflow: it calls /api/jobs/{id}/advance, and each call runs steps for up
    # to step_budget_seconds, so no single request runs long enough to time out.
    inline_pipeline: bool = False
    step_budget_seconds: float = 20.0
    # Scanned PDFs and images are read by a vision model (OCR) when a hosted provider is active.
    ocr_max_pages: int = 8

    # Chunking and retrieval
    chunk_size: int = 1000
    chunk_overlap: int = 150
    retrieval_k: int = 6
    embedder: str = "hashed"  # "hashed" (no download) or "fastembed" (neural; see requirements-fastembed.txt)
    fastembed_model: str = "BAAI/bge-small-en-v1.5"

    # LLM provider: "local" (offline, no API calls) or "openai_compatible"
    # openai_compatible works with Groq, Gemini (OpenAI endpoint), OpenRouter, Ollama and OpenAI.
    llm_provider: str = "local"
    llm_base_url: str = "https://api.groq.com/openai/v1"
    llm_api_key: str = ""
    llm_fast_model: str = "openai/gpt-oss-20b"
    llm_smart_model: str = "openai/gpt-oss-120b"
    llm_vision_model: str = "qwen/qwen3.8-27b"  # used for OCR; empty turns OCR off
    llm_timeout_seconds: float = 45.0
    llm_max_input_tokens: int = 6000
    # Reasoning models (such as gpt-oss) spend part of this on hidden reasoning before the answer.
    llm_max_output_tokens: int = 2048
    # Who may change the provider, models and keys in the AI settings page (comma-separated emails, admins only).
    # Empty: any admin in development; nobody in production, so a shared demo admin cannot redirect traffic.
    llm_settings_editors: str = ""
    # Replace emails, phone numbers, IBANs, card numbers and SSNs with placeholders before text is sent to a hosted
    # provider; the real values are put back into the reply.
    redact_pii: bool = True

    # Cost controls (USD per 1M tokens, used for estimates; free tiers are $0 billed but still metered)
    fast_input_price: float = 0.05
    fast_output_price: float = 0.08
    smart_input_price: float = 0.59
    smart_output_price: float = 0.79
    user_daily_token_budget: int = 200_000
    cache_ttl_seconds: int = 3600

    # API protection
    cors_origins: str = "http://localhost:5173,http://127.0.0.1:5173"
    rate_limit_per_minute: int = 30
    login_attempts_per_minute: int = 10
    # Stricter limits for the endpoints that spend AI tokens (per user, shared across server processes).
    uploads_per_hour: int = 30
    questions_per_minute: int = 12

    @property
    def resolved_database_url(self) -> str:
        if self.database_url:
            return self.database_url
        return f"sqlite:///{(self.data_dir / 'docflow.db').as_posix()}"

    @property
    def upload_dir(self) -> Path:
        return self.data_dir / "uploads"

    def can_edit_llm_settings(self, email: str, role: str) -> bool:
        if role != "admin":
            return False
        editors = {e.strip().lower() for e in self.llm_settings_editors.split(",") if e.strip()}
        if editors:
            return email.lower() in editors
        return self.environment != "production"

    @property
    def cors_origin_list(self) -> list[str]:
        return [origin.strip() for origin in self.cors_origins.split(",") if origin.strip()]

    def validate_for_runtime(self) -> None:
        """Refuse to start in production with insecure defaults."""
        if self.environment == "production" and self.jwt_secret == INSECURE_DEFAULT_SECRET:
            raise RuntimeError("DOCFLOW_JWT_SECRET must be set in production.")
        if self.environment == "production" and self.demo_users == DEFAULT_DEMO_USERS:
            raise RuntimeError("DOCFLOW_DEMO_USERS must be set in production; the default passwords are public.")
        if self.llm_provider == "openai_compatible" and not self.llm_api_key and "localhost" not in self.llm_base_url:
            raise RuntimeError("DOCFLOW_LLM_API_KEY is required when DOCFLOW_LLM_PROVIDER=openai_compatible.")
        if self.embedder not in {"hashed", "fastembed"}:
            raise RuntimeError("DOCFLOW_EMBEDDER must be 'hashed' or 'fastembed'.")
        if self.chunk_size <= self.chunk_overlap:
            raise RuntimeError("DOCFLOW_CHUNK_SIZE must be greater than DOCFLOW_CHUNK_OVERLAP.")


@lru_cache
def get_settings() -> Settings:
    settings = Settings()
    settings.validate_for_runtime()
    settings.data_dir.mkdir(parents=True, exist_ok=True)
    settings.upload_dir.mkdir(parents=True, exist_ok=True)
    return settings
