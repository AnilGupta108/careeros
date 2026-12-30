import json

import httpx
import pytest

from careeros import llm
from careeros.discovery import adapters
from careeros.security import Vault

from test_core import add_job, client, db  # noqa: F401
from test_cover import PROJECT_RESUME


@pytest.fixture
def vault(db, tmp_path):
    return Vault(db, tmp_path / "k.key")


def _transport(handler):
    return httpx.Client(transport=httpx.MockTransport(handler))


def test_openai_compatible_and_anthropic_wire_formats(db, vault):
    seen = []

    def openai(request):
        seen.append(request)
        return httpx.Response(200, json={"choices": [{"message": {"content": " OK "}}]})

    llm.save_config(db, vault, {"provider": "openai", "api_key": "sk-test", "enabled": True}, "admin")
    out = llm.complete(db, vault, "sys", "hello", client=_transport(openai))
    req = seen[-1]
    assert out["text"] == "OK" and str(req.url) == "https://api.openai.com/v1/chat/completions"
    assert req.headers["authorization"] == "Bearer sk-test"
    assert json.loads(req.content)["messages"][0] == {"role": "system", "content": "sys"}

    def anthropic(request):
        seen.append(request)
        return httpx.Response(200, json={"content": [{"type": "text", "text": "Hi"}]})

    llm.save_config(db, vault, {"provider": "anthropic", "api_key": "ak-test", "enabled": True}, "admin")
    assert llm.complete(db, vault, "sys", "hello", client=_transport(anthropic))["text"] == "Hi"
    req = seen[-1]
    assert str(req.url).endswith("/v1/messages") and req.headers["x-api-key"] == "ak-test"
    assert json.loads(req.content)["system"] == "sys" and "anthropic-version" in req.headers


def test_local_model_needs_no_key_and_remote_http_is_refused(db, vault):
    cfg = llm.save_config(db, vault, {"provider": "ollama", "model": "llama3.1", "enabled": True}, "admin")
    assert cfg["base_url"] == "http://127.0.0.1:11434/v1" and not cfg["has_api_key"]
    with pytest.raises(llm.LLMError, match="https"):
        llm.save_config(db, vault, {"provider": "openai_compatible", "model": "m", "base_url": "http://example.com/v1"}, "a")
    with pytest.raises(llm.LLMError, match="needs an API key"):
        llm.save_config(db, vault, {"provider": "gemini", "enabled": True}, "a")


def test_overload_falls_back_and_gemini_native_url_is_normalised(db, vault, monkeypatch):
    monkeypatch.setattr(llm.time, "sleep", lambda s: None)
    cfg = llm.save_config(db, vault, {"provider": "gemini", "base_url": "https://generativelanguage.googleapis.com/v1beta",
                                      "model": "gemini-3.8-flash", "fallback_model": "gemini-3.5-flash-lite",
                                      "api_key": "AQ.secret", "enabled": True}, "admin")
    assert cfg["base_url"] == "https://generativelanguage.googleapis.com/v1beta/openai"
    tried = []

    def handler(request):
        model = json.loads(request.content)["model"]
        tried.append(model)
        if model == "gemini-3.8-flash":
            return httpx.Response(503, json=[{"error": {"message": "high demand"}}])
        return httpx.Response(200, json={"choices": [{"message": {"content": "OK"}}]})

    out = llm.complete(db, vault, "s", "u", client=_transport(handler))
    assert out["model"] == "gemini-3.5-flash-lite" and tried == ["gemini-3.8-flash"] * 3 + ["gemini-3.5-flash-lite"]

    def timeout_then_ok(request):
        if json.loads(request.content)["model"] == "gemini-3.8-flash":
            raise httpx.ReadTimeout("slow", request=request)
        return httpx.Response(200, json={"choices": [{"message": {"content": "OK"}}]})

    assert llm.complete(db, vault, "s", "u", client=_transport(timeout_then_ok))["model"] == "gemini-3.5-flash-lite"

    retired = lambda r: httpx.Response(404, json=[{"error": {"message": "models/x is no longer available. key AQ.secret"}}])
    with pytest.raises(llm.LLMError) as exc:
        llm.complete(db, vault, "s", "u", client=_transport(retired))
    assert "no longer available" in str(exc.value) and "AQ.secret" not in str(exc.value)


def test_errors_are_safe_and_disabled_ai_is_refused(db, vault):
    llm.save_config(db, vault, {"provider": "openai", "api_key": "sk-secret-value", "enabled": False}, "admin")
    with pytest.raises(llm.LLMError, match="turned off"):
        llm.complete(db, vault, "s", "u")
    for status, msg in ((401, "rejected the API key"), (429, "rate limit"), (500, "HTTP 500")):
        with pytest.raises(llm.LLMError, match=msg) as exc:
            llm.complete(db, vault, "s", "u", require_enabled=False,
                         client=_transport(lambda r, s=status: httpx.Response(s, json={"error": "sk-secret-value"})))
        assert "sk-secret-value" not in str(exc.value)


def test_admin_ai_endpoints_never_return_secrets(client, monkeypatch):
    r = client.put("/api/admin/llm", json={"provider": "openai", "enabled": True})
    assert r.status_code == 400 and "API key" in r.json()["detail"]
    r = client.put("/api/admin/llm", json={"provider": "openai", "api_key": "sk-hidden-123", "enabled": True, "model": "gpt-4o-mini"})
    assert r.status_code == 200 and r.json()["has_api_key"]
    page = client.get("/api/admin/ai").text
    assert "sk-hidden-123" not in page and '"has_api_key":true' in page.replace(" ", "")
    assert "sk-hidden-123" not in client.get("/api/credentials").text

    monkeypatch.setattr("careeros.llm.complete", lambda *a, **k: {"text": "OK", "model": "gpt-4o-mini", "latency_ms": 12,
                                                                 "provider": "openai", "provider_id": "primary"})
    assert client.post("/api/admin/llm/test").json() == {"ok": True, "reply": "OK", "model": "gpt-4o-mini",
                                                          "provider_id": "primary", "latency_ms": 12}

    assert client.put("/api/admin/apis/adzuna", json={"app_id": "id1", "app_key": "key-hidden"}).json()["configured"]
    assert "key-hidden" not in client.get("/api/admin/ai").text
    assert not client.delete("/api/admin/apis/adzuna").json()["configured"]

    assert client.put("/api/admin/mail-oauth", json={"gmail": "123-abc.apps.googleusercontent.com", "microsoft": ""}).status_code == 200
    status = {p["provider"]: p["configured"] for p in client.get("/api/mail/status").json()}
    assert status == {"gmail": True, "microsoft": False, "imap": True}
    assert client.put("/api/admin/mail-oauth", json={"gmail": "bad id<script>"}).status_code == 400


def test_admin_ai_requires_admin_role(client):
    client.post("/api/users", json={"username": "op", "password": "correct horse battery", "role": "operator"})
    op = client.__class__(client.app, base_url="http://testserver")
    csrf = op.post("/api/login", json={"username": "op", "password": "correct horse battery"}).json()["csrf"]
    op.headers["X-CSRF-Token"] = csrf
    assert op.get("/api/admin/ai").status_code == 403
    assert op.put("/api/admin/llm", json={"provider": "ollama"}).status_code == 403


def test_polish_keeps_only_rewrites_that_pass_evidence_checks(client, monkeypatch):
    client.post("/api/profile/import", json={"text": PROJECT_RESUME, "source": "t"})
    client.post("/api/facts/bulk-verify", json={"ids": [f["id"] for f in client.get("/api/facts").json()]})
    job = add_job(client.app.state.db, "pl1", description="Python and PostgreSQL engineer")
    letter = client.post(f"/api/jobs/{job['id']}/cover-letter").json()
    originals = [p["text"] for p in letter["content"]["paragraphs"]]

    def fake(db, vault, system, user, **k):
        if "40%" in user:  # faithful rewrite of the metric sentence
            return {"text": "At Acme Corp, I cut API latency 40% using Python and PostgreSQL.", "model": "m", "latency_ms": 1}
        return {"text": user.replace(".", "") + ", and I led a 12-person team using Rust.", "model": "m", "latency_ms": 1}

    monkeypatch.setattr("careeros.llm.complete", fake)
    out = client.post(f"/api/cover-letters/{letter['id']}/polish").json()
    texts = [p["text"] for p in out["content"]["paragraphs"]]
    assert texts[0].startswith("At Acme Corp, I cut API latency 40%")
    assert texts[1:] == originals[1:]  # invented "12-person" / Rust rejected, originals kept
    assert out["valid"] and out["changed"] == 1 and out["kept_original"] == len(originals) - 1
    assert out["content"]["polished_by"] == "m"


def test_adzuna_uses_vault_credentials_and_parses(monkeypatch):
    urls = []
    monkeypatch.setattr(adapters, "fetch_json", lambda url, *a, **k: (urls.append(url) or {"results": [
        {"id": "9", "title": "<strong>Python</strong> Developer", "company": {"display_name": "Acme India"},
         "location": {"display_name": "Bengaluru, Karnataka"}, "salary_min": 900000, "salary_max": 1500000,
         "redirect_url": "https://www.adzuna.in/land/ad/9", "description": "Python role", "created": "2026-12-20T10:00:00Z"}]}, None, False))
    adapters.set_credential_lookup(lambda name: None)
    with pytest.raises(adapters.FetchError, match="Admin"):
        adapters.fetch_source("adzuna", "python@in")
    adapters.set_credential_lookup({"api:adzuna_app_id": "ID", "api:adzuna_app_key": "KEY"}.get)
    try:
        jobs, _, complete = adapters.fetch_source("adzuna", "python developer@in")
    finally:
        adapters.set_credential_lookup(lambda name: None)
    assert "/jobs/in/search/1?" in urls[-1] and "what=python+developer" in urls[-1] and not complete
    j = jobs[0]
    assert (j["title"], j["company"], j["salary_currency"], j["salary_max"]) == ("Python Developer", "Acme India", "INR", 1500000)
    with pytest.raises(adapters.FetchError, match="country"):
        adapters.fetch_source("adzuna", "python@zz")


def test_quota_walks_fallbacks_and_remembers_exhausted_models(db, vault):
    llm.save_config(db, vault, {"provider": "gemini", "model": "gemini-3.8-flash", "fallback_model": "gemini-x, gemini-y",
                                "api_key": "AQ.k", "enabled": True}, "admin")
    tried = []

    def handler(request):
        model = json.loads(request.content)["model"]
        tried.append(model)
        if model in ("gemini-3.8-flash", "gemini-x"):
            return httpx.Response(429, json=[{"error": {"message": "You exceeded your current quota"}}])
        return httpx.Response(200, json={"choices": [{"message": {"content": "OK"}}]})

    assert llm.complete(db, vault, "s", "u", client=_transport(handler))["model"] == "gemini-y"
    assert tried == ["gemini-3.8-flash", "gemini-x", "gemini-y"]
    tried.clear()
    assert llm.complete(db, vault, "s", "u", client=_transport(handler))["model"] == "gemini-y"
    assert tried == ["gemini-y"]  # rate-limited models are skipped while paused
    paused = llm.public_config(db, vault)["chain"][0]["paused_models"]
    assert set(paused) == {"gemini-3.8-flash", "gemini-x"}
    llm.clear_cooldowns(db, "admin")
    assert llm.public_config(db, vault)["chain"][0]["paused_models"] == {}


def test_quota_error_includes_provider_reason_and_auto_fallbacks_can_be_disabled(db, vault):
    llm.save_config(db, vault, {"provider": "gemini", "model": "m1", "api_key": "AQ.k", "enabled": True,
                                "auto_fallback": False}, "admin")
    tried = []

    def handler(request):
        tried.append(json.loads(request.content)["model"])
        return httpx.Response(429, json={"error": {"message": "Quota exceeded for AQ.k"}})

    with pytest.raises(llm.LLMError) as exc:
        llm.complete(db, vault, "s", "u", client=_transport(handler))
    assert tried == ["m1"] and "Quota exceeded" in str(exc.value) and "AQ.k" not in str(exc.value)
    assert llm.model_list(llm.get_chain(db)[0] | {"auto_fallback": True})[1:] == llm.PROVIDERS["gemini"]["fallbacks"]


def test_list_and_probe_models(db, vault):
    llm.save_config(db, vault, {"provider": "gemini", "model": "a", "api_key": "AQ.k", "enabled": True}, "admin")

    def handler(request):
        if request.method == "GET":
            return httpx.Response(200, json={"data": [{"id": "models/a"}, {"id": "models/b"}, {"id": "models/text-embedding"}]})
        if json.loads(request.content)["model"] == "a":
            return httpx.Response(429, json={"error": {"message": "quota"}})
        return httpx.Response(200, json={"choices": [{"message": {"content": "OK"}}]})

    assert llm.list_models(db, vault, "primary", client=_transport(handler)) == {"chat": ["a", "b"], "other": ["text-embedding"]}
    out = llm.probe_models(db, vault, "primary", ["a", "b"], client=_transport(handler))
    assert [(r["model"], r["ok"]) for r in out] == [("a", False), ("b", True)] and out[0]["kind"] == "quota"
