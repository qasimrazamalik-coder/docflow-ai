"""Admin LLM settings: access control, validation, key encryption and runtime switching. No network calls."""

import os
import tempfile

os.environ.setdefault("DOCFLOW_DATA_DIR", tempfile.mkdtemp(prefix="docflow-settings-"))
os.environ.update(
    DOCFLOW_LLM_PROVIDER="local",
    DOCFLOW_JWT_SECRET=os.environ.get("DOCFLOW_JWT_SECRET", "test-secret"),
    DOCFLOW_RATE_LIMIT_PER_MINUTE="1000",
    DOCFLOW_LOGIN_ATTEMPTS_PER_MINUTE="1000",
)

import pytest  # noqa: E402
from app import llm_settings  # noqa: E402
from app.main import app, get_router  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

FAKE_KEY = "gsk_test_0123456789abcdefWXYZ"


@pytest.fixture(scope="module")
def client():
    c = TestClient(app)
    yield c
    # Leave the shared app on the offline engine for any later tests.
    c.put("/api/admin/llm", headers=login(c), json={"provider": "local"})


def login(client, email="demo@docflow.ai", password="demo12345"):
    r = client.post("/api/auth/login", json={"email": email, "password": password})
    assert r.status_code == 200, r.text
    return {"Authorization": f"Bearer {r.json()['access_token']}"}


def test_non_admin_is_forbidden(client):
    headers = login(client, "viewer@docflow.ai", "viewer12345")
    assert client.get("/api/admin/llm", headers=headers).status_code == 403
    assert client.put("/api/admin/llm", headers=headers, json={"provider": "local"}).status_code == 403
    assert client.get("/api/admin/llm").status_code == 401


def test_menu_lists_providers(client):
    body = client.get("/api/admin/llm", headers=login(client)).json()
    ids = [p["id"] for p in body["providers"]]
    assert {"local", "groq", "gemini", "ollama", "custom"} <= set(ids)
    assert body["active"]["provider"] == "local"


def test_key_required_for_hosted_provider(client):
    r = client.put("/api/admin/llm", headers=login(client), json={"provider": "groq"})
    assert r.status_code == 400 and "API key" in r.json()["detail"]


def test_save_switches_router_and_never_returns_key(client):
    headers = login(client)
    r = client.put("/api/admin/llm", headers=headers, json={"provider": "groq", "api_key": FAKE_KEY})
    assert r.status_code == 200, r.text
    assert FAKE_KEY not in r.text
    groq = next(p for p in r.json()["providers"] if p["id"] == "groq")
    assert groq["has_key"] and groq["key_hint"] == "••••WXYZ" and groq["key_source"] == "saved"

    router = get_router()
    assert router.settings.llm_provider == "openai_compatible" and router.settings.llm_api_key == FAKE_KEY
    assert router.model_for("fast") == "llama-3.1-8b-instant"
    assert client.get("/api/health").json()["llm_provider"] == "openai_compatible"

    saved = llm_settings.load_saved()
    assert FAKE_KEY not in str(saved)  # encrypted at rest

    # Switching back keeps the saved Groq key for later.
    r = client.put("/api/admin/llm", headers=headers, json={"provider": "local"})
    assert r.status_code == 200 and get_router().settings.llm_provider == "local"
    assert next(p for p in r.json()["providers"] if p["id"] == "groq")["has_key"]

    r = client.put("/api/admin/llm", headers=headers, json={"provider": "groq", "clear_key": True})
    assert r.status_code == 400  # key removed, so Groq can no longer be selected


def test_rejects_unknown_provider_and_unsafe_url(client):
    headers = login(client)
    assert client.put("/api/admin/llm", headers=headers, json={"provider": "nope"}).status_code == 400
    body = {"provider": "custom", "base_url": "http://example.com/v1", "fast_model": "m"}
    r = client.put("/api/admin/llm", headers=headers, json=body)
    assert r.status_code == 400 and "https" in r.json()["detail"]


def test_preset_url_cannot_be_overridden():
    env = get_router().settings
    _, result = llm_settings.candidate(env, {}, "groq", "https://evil.example/v1", None, None, FAKE_KEY, False)
    assert result.llm_base_url == "https://api.groq.com/openai/v1"


def test_test_endpoint_offline(client):
    r = client.post("/api/admin/llm/test", headers=login(client), json={"provider": "local"})
    assert r.status_code == 200 and r.json()["ok"]


def test_key_encryption_round_trip():
    token = llm_settings.encrypt_key(FAKE_KEY, "secret-a")
    assert FAKE_KEY not in token
    assert llm_settings.decrypt_key(token, "secret-a") == FAKE_KEY
    assert llm_settings.decrypt_key(token, "secret-b") is None


def test_editor_allowlist():
    from app.config import Settings

    dev = Settings(environment="development", jwt_secret="x")
    assert dev.can_edit_llm_settings("demo@docflow.ai", "admin")
    assert not dev.can_edit_llm_settings("viewer@docflow.ai", "user")
    prod = Settings(environment="production", jwt_secret="x")
    assert not prod.can_edit_llm_settings("demo@docflow.ai", "admin")  # shared demo admin is read-only
    named = Settings(environment="production", jwt_secret="x", llm_settings_editors="Owner@Co.com")
    assert named.can_edit_llm_settings("owner@co.com", "admin")
    assert not named.can_edit_llm_settings("demo@docflow.ai", "admin")
    assert not named.can_edit_llm_settings("owner@co.com", "user")


def test_get_reports_editable(client):
    assert client.get("/api/admin/llm", headers=login(client)).json()["editable"] is True


@pytest.mark.parametrize(
    "url",
    [
        "http://localhost:11434/v1",
        "https://127.0.0.1/v1",
        "https://10.0.0.5/v1",
        "https://169.254.169.254/v1",
        "https://api.internal/v1",
        "http://api.example.com/v1",
    ],
)
def test_production_blocks_internal_urls(url):
    with pytest.raises(llm_settings.SettingsError):
        llm_settings.validate_base_url(url, production=True)


def test_production_allows_public_https():
    url = "https://api.example.com/v1/"
    assert llm_settings.validate_base_url(url, production=True) == "https://api.example.com/v1"


def test_apply_clears_cache_and_keeps_in_flight_snapshot():
    from app.config import Settings
    from app.llm import AIRouter

    router = AIRouter(Settings(llm_provider="local", jwt_secret="x"))
    router.cache.set("k", "old answer")
    before = router._state
    router.apply(Settings(llm_provider="local", jwt_secret="x", llm_fast_model="other"))
    assert router.cache.get("k") is None
    assert router._state is not before and before.settings.llm_fast_model != "other"


def test_production_refuses_default_demo_passwords():
    from app.config import Settings

    with pytest.raises(RuntimeError, match="DOCFLOW_DEMO_USERS"):
        Settings(environment="production", jwt_secret="x" * 40).validate_for_runtime()
    Settings(
        environment="production", jwt_secret="x" * 40, demo_users="a@b.co:long-random-pass:user"
    ).validate_for_runtime()


def test_router_follows_settings_saved_by_another_instance(client):
    from app.main import current_router

    value, _ = llm_settings.candidate(get_router().settings, {}, "groq", None, None, None, FAKE_KEY, False)
    llm_settings.store(value, "other-instance@docflow.ai")  # as if a different server process saved it
    try:
        assert current_router().settings.llm_provider == "openai_compatible"
    finally:
        local, _ = llm_settings.candidate(get_router().settings, {}, "local", None, None, None, None, False)
        llm_settings.store(local, "other-instance@docflow.ai")
        assert current_router().settings.llm_provider == "local"
