"""Admin-managed LLM provider settings.

The admin picks a provider from a fixed menu, sets the fast and smart models and saves an API key per provider.
Saved values override the DOCFLOW_LLM_* environment variables. API keys are encrypted at rest with a key derived
from DOCFLOW_JWT_SECRET and are never returned to the browser; the API only reports the last four characters.
"""

import base64
import hashlib
import ipaddress
import logging
from dataclasses import dataclass
from typing import Any
from urllib.parse import urlparse

from cryptography.fernet import Fernet, InvalidToken
from sqlalchemy import select

from .config import Settings
from .db import app_settings, get_engine, utcnow

log = logging.getLogger("docflow.llm_settings")
SETTINGS_KEY = "llm"


@dataclass(frozen=True)
class Provider:
    id: str
    label: str
    base_url: str
    fast_model: str
    smart_model: str
    needs_key: bool
    key_url: str
    editable_url: bool = False
    vision_model: str = ""  # used to read scanned PDFs and images; empty turns OCR off for this provider


# Model defaults are suggestions; the admin can load the provider's live model list in the Settings page.
PROVIDERS: dict[str, Provider] = {
    p.id: p
    for p in (
        Provider("local", "Offline engine (no API)", "", "local-extractive", "local-extractive", False, ""),
        Provider(
            "groq",
            "Groq",
            "https://api.groq.com/openai/v1",
            "openai/gpt-oss-20b",
            "openai/gpt-oss-120b",
            True,
            "https://console.groq.com/keys",
            vision_model="qwen/qwen3.8-27b",
        ),
        Provider(
            "gemini",
            "Google Gemini",
            "https://generativelanguage.googleapis.com/v1beta/openai",
            "gemini-2.0-flash-lite",
            "gemini-2.0-flash",
            True,
            "https://aistudio.google.com/apikey",
            vision_model="gemini-2.0-flash",
        ),
        Provider(
            "openrouter", "OpenRouter", "https://openrouter.ai/api/v1", "", "", True, "https://openrouter.ai/keys"
        ),
        Provider(
            "openai", "OpenAI", "https://api.openai.com/v1", "", "", True, "https://platform.openai.com/api-keys"
        ),
        Provider(
            "ollama", "Ollama (self-hosted)", "http://localhost:11434/v1", "llama3.2:3b", "qwen2.5:7b", False, "", True
        ),
        Provider("custom", "Other OpenAI-compatible API", "", "", "", False, "", True),
    )
}


class SettingsError(ValueError):
    pass


def _fernet(secret: str) -> Fernet:
    digest = hashlib.sha256(f"docflow-llm-keys:{secret}".encode()).digest()
    return Fernet(base64.urlsafe_b64encode(digest))


def encrypt_key(plain: str, secret: str) -> str:
    return _fernet(secret).encrypt(plain.encode()).decode()


def decrypt_key(token: str, secret: str) -> str | None:
    try:
        return _fernet(secret).decrypt(token.encode()).decode()
    except (InvalidToken, ValueError):
        log.warning("a saved LLM API key could not be decrypted (was DOCFLOW_JWT_SECRET changed?); ignoring it")
        return None


def key_hint(key: str | None) -> str | None:
    return f"••••{key[-4:]}" if key and len(key) >= 8 else ("••••" if key else None)


def env_provider_id(env: Settings) -> str:
    """Which menu entry the DOCFLOW_LLM_* environment variables describe."""
    if env.llm_provider != "openai_compatible":
        return "local"
    host = urlparse(env.llm_base_url).hostname or ""
    for provider in PROVIDERS.values():
        if provider.base_url and urlparse(provider.base_url).hostname == host:
            return provider.id
    return "custom"


LOCAL_HOSTS = {"localhost", "127.0.0.1", "::1", "host.docker.internal"}


def validate_base_url(url: str, production: bool = False) -> str:
    url = url.strip().rstrip("/")
    parsed = urlparse(url)
    host = (parsed.hostname or "").lower()
    if parsed.scheme not in {"http", "https"} or not host:
        raise SettingsError("Base URL must be a full http(s) URL.")
    if production:
        try:
            ip = ipaddress.ip_address(host)
        except ValueError:
            ip = None
        internal = host in LOCAL_HOSTS or host.endswith((".internal", ".local", ".localhost"))
        if internal or (ip is not None and not ip.is_global):
            raise SettingsError("Private, local and internal addresses are not allowed in production.")
        if parsed.scheme != "https":
            raise SettingsError("Use an https URL.")
    elif parsed.scheme == "http" and host not in LOCAL_HOSTS:
        raise SettingsError("Use https for remote providers; plain http is allowed only for localhost.")
    return url


def load_saved() -> dict[str, Any]:
    with get_engine().connect() as conn:
        value = conn.execute(select(app_settings.c.value).where(app_settings.c.key == SETTINGS_KEY)).scalar()
    return dict(value or {})


def saved_stamp() -> Any:
    """When the saved settings last changed (None if never saved). Cheap check other instances use to stay in sync."""
    with get_engine().connect() as conn:
        return conn.execute(select(app_settings.c.updated_at).where(app_settings.c.key == SETTINGS_KEY)).scalar()


def store(value: dict[str, Any], updated_by: str) -> None:
    with get_engine().begin() as conn:
        exists = conn.execute(select(app_settings.c.key).where(app_settings.c.key == SETTINGS_KEY)).scalar()
        if exists:
            conn.execute(
                app_settings.update()
                .where(app_settings.c.key == SETTINGS_KEY)
                .values(value=value, updated_by=updated_by, updated_at=utcnow())
            )
        else:
            conn.execute(app_settings.insert().values(key=SETTINGS_KEY, value=value, updated_by=updated_by))


def provider_key(provider_id: str, saved: dict[str, Any], env: Settings) -> tuple[str | None, str | None]:
    """Return (api_key, source) for a provider: a saved key wins over the environment key."""
    token = (saved.get("keys") or {}).get(provider_id)
    if token:
        key = decrypt_key(token, env.jwt_secret)
        if key:
            return key, "saved"
    if env.llm_api_key and env_provider_id(env) == provider_id:
        return env.llm_api_key, "environment"
    return None, None


def effective_settings(env: Settings, saved: dict[str, Any] | None = None) -> Settings:
    """Environment settings with the admin's saved choices applied on top."""
    saved = load_saved() if saved is None else saved
    if not saved.get("provider"):
        return env
    provider_id = saved["provider"]
    provider = PROVIDERS.get(provider_id)
    if provider is None:
        return env
    if provider_id == "local":
        return env.model_copy(update={"llm_provider": "local"})
    key, _ = provider_key(provider_id, saved, env)
    return env.model_copy(
        update={
            "llm_provider": "openai_compatible",
            "llm_base_url": saved.get("base_url") or provider.base_url,
            "llm_api_key": key or "",
            "llm_fast_model": saved.get("fast_model") or provider.fast_model,
            "llm_smart_model": saved.get("smart_model") or provider.smart_model,
            "llm_vision_model": provider.vision_model,
        }
    )


def candidate(
    env: Settings,
    saved: dict[str, Any],
    provider_id: str,
    base_url: str | None,
    fast_model: str | None,
    smart_model: str | None,
    api_key: str | None,
    clear_key: bool,
) -> tuple[dict[str, Any], Settings]:
    """Validate a proposed configuration. Returns (new saved value, settings it produces). Raises SettingsError."""
    provider = PROVIDERS.get(provider_id)
    if provider is None:
        raise SettingsError("Unknown provider.")
    keys = dict(saved.get("keys") or {})
    if clear_key:
        keys.pop(provider_id, None)
    if api_key and api_key.strip():
        if provider_id == "local":
            raise SettingsError("The offline engine does not use an API key.")
        keys[provider_id] = encrypt_key(api_key.strip(), env.jwt_secret)

    value: dict[str, Any] = {"provider": provider_id, "keys": keys}
    if provider_id != "local":
        url = (base_url or "").strip() if provider.editable_url else ""
        production = env.environment == "production"
        value["base_url"] = validate_base_url(url, production) if url else ""
        if production and provider.editable_url and not url:
            validate_base_url(provider.base_url, production)
        if provider.editable_url and not (url or provider.base_url):
            raise SettingsError("Enter the provider's base URL.")
        value["fast_model"] = (fast_model or "").strip() or provider.fast_model
        value["smart_model"] = (smart_model or "").strip() or provider.smart_model or value["fast_model"]
        if not value["fast_model"]:
            raise SettingsError("Choose a fast model.")
    result = effective_settings(env, value)
    if provider.needs_key and not result.llm_api_key:
        raise SettingsError(f"{provider.label} needs an API key.")
    return value, result


def base_url_host(value: dict[str, Any]) -> str:
    provider = PROVIDERS.get(str(value.get("provider")))
    url = value.get("base_url") or (provider.base_url if provider else "")
    return urlparse(url).hostname or "-"


def describe(env: Settings, saved: dict[str, Any] | None = None) -> dict[str, Any]:
    """Safe view of the settings for the admin page. Never includes a key."""
    saved = load_saved() if saved is None else saved
    active = effective_settings(env, saved)
    active_id = saved.get("provider") if saved.get("provider") in PROVIDERS else env_provider_id(env)
    providers = []
    for p in PROVIDERS.values():
        key, source = provider_key(p.id, saved, env)
        providers.append(
            {
                "id": p.id,
                "label": p.label,
                "base_url": p.base_url,
                "default_fast_model": p.fast_model,
                "default_smart_model": p.smart_model,
                "needs_key": p.needs_key,
                "key_url": p.key_url,
                "editable_url": p.editable_url,
                "has_key": bool(key),
                "key_hint": key_hint(key),
                "key_source": source,
            }
        )
    return {
        "active": {
            "provider": active_id,
            "base_url": active.llm_base_url if active.llm_provider == "openai_compatible" else "",
            "fast_model": active.llm_fast_model if active.llm_provider == "openai_compatible" else "local-extractive",
            "smart_model": active.llm_smart_model if active.llm_provider == "openai_compatible" else "local-extractive",
            "source": "saved" if saved.get("provider") else "environment",
        },
        "providers": providers,
    }
