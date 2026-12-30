from __future__ import annotations

import json
from datetime import datetime, timezone

import httpx
import pytest

from careeros import cloud
from careeros.cloud import CloudRegistry
from careeros.security import Vault

from test_core import client, db  # noqa: F401


AWS_SECRET = "wJalrXUtnFEMI/K7MDENG+bPxRfiCYEXAMPLEKEY"


def mocked(handler):
    return lambda **kwargs: httpx.Client(transport=httpx.MockTransport(handler), **kwargs)


def registry(db, tmp_path, handler=lambda _request: httpx.Response(200)):
    vault = Vault(db, tmp_path / "vault.key")
    return CloudRegistry(db, vault, client_factory=mocked(handler)), vault


def setup_r2(reg, actor="admin"):
    reg.configure("r2", {"account_id": "a" * 32, "bucket": "career-backups",
                          "access_key_id": "access-id", "secret_access_key": "secret-value"}, actor)
    reg.enable("r2", True, actor)


def test_sigv4_key_derivation_matches_aws_published_example():
    # AWS SigV4 signing-key example inputs (secret/date/region/service) from the official signing guide.
    assert cloud._signing_key(AWS_SECRET, "20150830", "us-east-1", "iam").hex() == (
        "c4afb1cc5771d871763a393e44b703571b55cc28424d1a5e86da6ed3c154a4b9"
    )


def test_sigv4_request_matches_aws_iam_list_users_signature_vector():
    headers = cloud.sign_v4(
        "GET", "https://iam.amazonaws.com/?Action=ListUsers&Version=2010-05-08",
        {"content-type": "application/x-www-form-urlencoded; charset=utf-8"}, b"",
        "AKIAIOSFODNN7EXAMPLE", AWS_SECRET, region="us-east-1", service="iam",
        now=datetime(2015, 8, 30, 12, 36, tzinfo=timezone.utc),
    )
    assert headers["Authorization"].endswith("Signature=5d672d79c15b13162d9279b0855cfba6789a8edb4c82c400e06b5924a6f2b5d7")


def test_registry_is_disabled_by_default_and_secrets_are_write_only(db, tmp_path):
    reg, vault = registry(db, tmp_path)
    status = reg.public_status()
    assert all(not p["enabled"] for p in status["providers"].values())
    assert status["providers"]["r2"]["usage"] == "manual quota verification required"
    reg.configure("resend", {"api_key": "resend-secret-value", "from_address": "career@example.test"}, "admin")
    assert vault.get("cloud:resend_api_key") == "resend-secret-value"
    assert "resend-secret-value" not in json.dumps(reg.public_status())
    assert "api_key" not in json.dumps(reg.public_status())
    with pytest.raises(RuntimeError, match="disabled"):
        reg.send_email("to@example.test", "test", "body")


def test_r2_put_get_and_list_use_signed_s3_requests(db, tmp_path):
    seen = []
    def handler(request):
        seen.append(request)
        assert request.headers["Authorization"].startswith("AWS4-HMAC-SHA256 Credential=access-id/")
        assert request.headers["x-amz-content-sha256"]
        if request.method == "GET" and request.url.query:
            return httpx.Response(200, content=b"<ListBucketResult><Contents><Key>backups/a.db</Key></Contents></ListBucketResult>")
        if request.method == "GET":
            return httpx.Response(200, content=b"backup-bytes")
        return httpx.Response(200)
    reg, _ = registry(db, tmp_path, handler)
    setup_r2(reg)
    assert reg.put_object("backups/a.db", b"backup-bytes")["bytes"] == 12
    assert reg.get_object("backups/a.db") == b"backup-bytes"
    assert reg.list_objects(1) == ["backups/a.db"]
    assert [r.method for r in seen] == ["PUT", "GET", "GET"]
    assert seen[0].content == b"backup-bytes"


def test_resend_sends_expected_payload(db, tmp_path):
    seen = []
    def handler(request):
        seen.append(request)
        return httpx.Response(200, json={"id": "mail-123"})
    reg, _ = registry(db, tmp_path, handler)
    reg.configure("resend", {"api_key": "re_test_secret", "from_address": "from@example.test"}, "admin")
    reg.enable("resend", True, "admin")
    result = reg.send_email("to@example.test", "Hello", "Body")
    assert result == {"ok": True, "provider_id": "mail-123"}
    assert seen[0].url == "https://api.resend.com/emails"
    assert seen[0].headers["Authorization"] == "Bearer re_test_secret"
    assert json.loads(seen[0].content) == {"from": "from@example.test", "to": ["to@example.test"], "subject": "Hello", "text": "Body"}


def test_sentry_envelope_scrubs_pii_secrets_and_urls(db, tmp_path):
    captured = []
    requests = []
    def handler(request):
        captured.append(request.content.decode())
        requests.append(request)
        return httpx.Response(200, json={"id": "ok"})
    reg, _ = registry(db, tmp_path, handler)
    reg.configure("sentry", {"dsn": "https://publickey@example.ingest.sentry.io/123"}, "admin")
    reg.enable("sentry", True, "admin")
    reg._send_sentry("failed for jane@example.com 555-123-4567 10.0.0.1 https://private.test/?x=y api_key=supersecret", "RuntimeError")
    assert len(captured) == 1
    for private in ("jane@example.com", "555-123-4567", "10.0.0.1", "private.test", "supersecret"):
        assert private not in captured[0]
    assert "[email]" in captured[0] and "[ip]" in captured[0] and "[redacted]" in captured[0]
    assert requests[0].url.host == "example.ingest.sentry.io" and requests[0].url.username in (None, "")
    assert requests[0].url.params["sentry_key"] == "publickey"
    assert "dsn" not in captured[0]


def test_supabase_health_is_real_rest_request(db, tmp_path):
    seen = []
    def handler(request):
        seen.append(request)
        return httpx.Response(200, json={"info": "ok"})
    reg, _ = registry(db, tmp_path, handler)
    reg.configure("supabase", {"project_url": "https://project.supabase.co", "anon_key": "anon-secret"}, "admin")
    result = reg.health("supabase")
    assert result["ok"] and seen[0].url == "https://project.supabase.co/auth/v1/health"
    assert seen[0].headers["apikey"] == "anon-secret"


def test_supabase_storage_uploads_signed_path_style_and_validates_endpoint(db, tmp_path):
    seen = []
    def handler(request):
        seen.append(request)
        return httpx.Response(200, content=b"<ListBucketResult/>")
    reg, _ = registry(db, tmp_path, handler)
    cfg = {"endpoint": "https://abc.storage.supabase.co/storage/v1/s3", "region": "us-east-1", "bucket": "careeros-backups",
           "access_key_id": "AKID", "secret_access_key": "SECRET"}
    reg.configure("supabase_storage", cfg, "admin")
    assert reg.health("supabase_storage")["ok"]
    reg.enable("supabase_storage", True, "admin")
    assert reg.active_store() == "supabase_storage"
    reg.put_object("backups/a.db", b"data")
    put = seen[-1]
    assert put.method == "PUT" and put.url.path == "/storage/v1/s3/careeros-backups/backups/a.db"
    assert "us-east-1/s3/aws4_request" in put.headers["authorization"] and "SECRET" not in str(put.headers)
    with pytest.raises(ValueError):
        reg.configure("supabase_storage", {**cfg, "endpoint": "https://evil.example.com/s3"}, "admin")


def test_supabase_login_requires_confirmed_email_and_existing_local_account(db, tmp_path):
    reply = {"user": {"email": "Me@Example.com", "email_confirmed_at": "2026-01-01T00:00:00Z"}}
    seen = []
    def handler(request):
        seen.append(request)
        return httpx.Response(200, json=reply)
    reg, _ = registry(db, tmp_path, handler)
    reg.configure("supabase", {"project_url": "https://project.supabase.co", "anon_key": "anon"}, "admin")
    assert reg.supabase_login("me@example.com", "pw") is None  # disabled by default
    reg.enable("supabase", True, "admin")
    assert reg.supabase_login("me@example.com", "pw") == "me@example.com"
    assert seen[-1].url.path == "/auth/v1/token" and seen[-1].headers["apikey"] == "anon"
    reply["user"]["email_confirmed_at"] = None
    assert reg.supabase_login("me@example.com", "pw") is None


def test_supabase_login_route_only_admits_existing_local_accounts(client):
    reg = client.app.state.cloud_registry
    reg.supabase_login_check = lambda email, password: (email.lower(), "") if password == "ok" else (None, "wrong password")
    r = client.post("/api/login/supabase", json={"email": "ghost@example.com", "password": "ok"})
    assert r.status_code == 200 and r.json()["user"]["role"] == "viewer"
    r = client.post("/api/login/supabase", json={"email": "ghost@example.com", "password": "bad"})
    assert r.status_code == 401 and r.json()["detail"] == "wrong password"
    assert "supabase" in client.get("/api/login/options").json()


def test_health_all_and_supabase_auth_test_routes(client):
    reg = client.app.state.cloud_registry
    assert client.post("/api/admin/cloud/health-all", json={}).json()["checked"] == {}
    assert client.post("/api/admin/cloud/supabase-auth-test", json={"email": "a@b.co", "password": "x"}).status_code == 400
    reg.is_enabled = lambda name: True
    reg.supabase_login_check = lambda email, password: ("nobody@example.com", "")
    result = client.post("/api/admin/cloud/supabase-auth-test", json={"email": "a@b.co", "password": "x"}).json()
    assert result["ok"] is True and "will be created" in result["reason"] and "viewer" in result["reason"]
    put = client.put("/api/admin/cloud/supabase-access", json={"self_signup": False, "admin_emails": "Boss@Example.com"}).json()
    assert put == {"self_signup": False, "admin_emails": ["boss@example.com"]}
    assert client.post("/api/signup/supabase", json={"email": "a@b.co", "password": "longenough"}).status_code == 403


def test_supabase_login_provisions_viewer_and_listed_admin(client):
    from fastapi.testclient import TestClient
    reg = client.app.state.cloud_registry
    reg.supabase_login_check = lambda email, password: (email.lower(), "")
    c2 = TestClient(client.app, base_url="http://testserver")
    assert c2.post("/api/login/supabase", json={"email": "New@Example.com", "password": "x"}).status_code == 200
    assert c2.get("/api/me").json()["user"]["role"] == "viewer"
    client.put("/api/admin/cloud/supabase-access", json={"self_signup": False, "admin_emails": "boss@example.com"})
    assert TestClient(client.app, base_url="http://testserver").post("/api/login/supabase", json={"email": "other@example.com", "password": "x"}).status_code == 401
    c3 = TestClient(client.app, base_url="http://testserver")
    assert c3.post("/api/login/supabase", json={"email": "boss@example.com", "password": "x"}).status_code == 200
    assert c3.get("/api/me").json()["user"]["role"] == "admin"


def test_resend_health_accepts_sending_only_key_but_rejects_bad_key(db, tmp_path):
    reg, _ = registry(db, tmp_path, lambda r: httpx.Response(401, json={"name": "restricted_api_key", "message": "x"}))
    reg.configure("resend", {"api_key": "re_secret", "from_address": "a@example.com"}, "admin")
    assert reg.health("resend")["ok"]
    reg2, _ = registry(db, tmp_path, lambda r: httpx.Response(401, json={"name": "validation_error", "message": "API key is invalid"}))
    reg2.configure("resend", {"api_key": "re_bad", "from_address": "a@example.com"}, "admin")
    assert not reg2.health("resend")["ok"]


def test_kill_switch_disables_every_provider_and_status_never_returns_secrets(client):
    reg = client.app.state.cloud_registry
    reg.configure("resend", {"api_key": "never-return-this", "from_address": "sender@example.test"}, "admin")
    reg.enable("resend", True, "admin")
    response = client.post("/api/admin/cloud/kill-switch", json={"disabled": True})
    assert response.status_code == 200 and response.json()["kill_switch"] is True
    assert all(not p["enabled"] for p in response.json()["providers"].values())
    assert client.post("/api/admin/cloud/providers/resend/enabled", json={"enabled": True}).status_code == 400
    assert client.post("/api/admin/cloud/kill-switch", json={"disabled": False}).json()["kill_switch"] is False
    result = client.get("/api/admin/cloud").json()
    assert all(not p["enabled"] for p in result["providers"].values())
    assert "never-return-this" not in json.dumps(result)
    assert "api_key" not in json.dumps(result)
    deployment = client.get("/api/admin/cloud/deployment").text
    assert "never-return-this" not in deployment


def test_cloud_routes_are_admin_only(client):
    app = client.app
    auth = app.state.auth
    from fastapi.testclient import TestClient
    for role in ("viewer", "operator"):
        username = "cloud_" + role
        auth.create_user(username, "correct horse battery", role, actor="test")
        other = TestClient(app, base_url="http://testserver")
        login = other.post("/api/login", json={"username": username, "password": "correct horse battery"})
        other.headers["X-CSRF-Token"] = login.json()["csrf"]
        assert other.get("/api/admin/cloud").status_code == 403
        assert other.get("/api/admin/cloud/deployment").status_code == 403


def test_confirm_is_required_for_email_and_backup_upload(client):
    assert client.post("/api/admin/cloud/send-test-email", json={"to": "to@example.test"}).status_code == 400
    assert client.post("/api/admin/cloud/providers/sentry/health", json={"send_test_event": True}).status_code == 400
    backup = client.post("/api/backups")
    assert backup.status_code == 200
    assert client.post("/api/admin/cloud/upload-latest-backup", json={}).status_code == 400


def test_backup_upload_failure_keeps_local_fallback(db, tmp_path):
    reg, vault = registry(db, tmp_path, lambda request: httpx.Response(503))
    setup_r2(reg)
    backup = tmp_path / "careeros-test.db"
    backup.write_bytes(b"local database backup")
    outcome = cloud.backup_created(db, vault, backup)
    assert outcome["local"] == "ok" and outcome["r2"] == "failed"
    assert backup.read_bytes() == b"local database backup"
    saved = json.loads(db.one("SELECT value FROM settings WHERE key='cloud.backup_status'")["value"])
    assert saved["r2"] == "failed"


def test_deployment_status_reports_real_configuration_and_backup_facts(client, monkeypatch):
    monkeypatch.setenv("CAREEROS_SECURE_COOKIES", "1")
    deployment = client.get("/api/admin/cloud/deployment").json()
    assert deployment["version"]
    assert deployment["uptime_seconds"] >= 0
    assert isinstance(deployment["worker"]["alive"], bool)
    assert deployment["secure_cookies"] is True
    assert deployment["redirect_base_https"] is False
    assert deployment["last_backup"] is None


def test_r2_delete_and_rejects_traversal(db, tmp_path):
    methods = []
    reg, _ = registry(db, tmp_path, lambda request: (methods.append(request.method), httpx.Response(204))[1])
    setup_r2(reg)
    assert reg.delete_object("backups/old.db") is True
    assert methods == ["DELETE"]
    with pytest.raises(ValueError, match="invalid object key"):
        reg.put_object("backups/../outside.db", b"x")


def test_sentry_health_validation_sends_nothing_until_test_requested(db, tmp_path):
    calls = []
    reg, _ = registry(db, tmp_path, lambda request: (calls.append(request), httpx.Response(200))[1])
    reg.configure("sentry", {"dsn": "https://publickey@example.ingest.sentry.io/123"}, "admin")
    checked = reg.health("sentry")
    assert checked["ok"] and "no event sent" in checked["reason"]
    assert calls == []
    reg.enable("sentry", True, "admin")
    assert reg.health("sentry", send_test_event=True)["ok"]
    assert len(calls) == 1


def test_api_confirmations_gate_external_sends_and_uploads(client, monkeypatch):
    sent = []
    client.app.state.cloud_registry.send_email = lambda to, subject, text: sent.append((to, subject, text)) or {"ok": True, "provider_id": "test-id"}
    assert client.post("/api/admin/cloud/send-test-email", json={"to": "to@example.test"}).status_code == 400
    response = client.post("/api/admin/cloud/send-test-email", json={"to": "to@example.test", "confirm": True})
    assert response.status_code == 200 and sent[0][0] == "to@example.test"

    assert client.post("/api/backups").status_code == 200
    assert client.post("/api/admin/cloud/upload-latest-backup", json={}).status_code == 400
    monkeypatch.setattr(cloud, "upload_backup", lambda _db, _vault, _path: {"ok": True, "key": "backups/backup.db"})
    response = client.post("/api/admin/cloud/upload-latest-backup", json={"confirm": True})
    assert response.status_code == 200 and response.json()["ok"] is True


def test_fastapi_exception_handler_captures_best_effort_only_when_enabled(client):
    registry_obj = client.app.state.cloud_registry
    registry_obj.configure("sentry", {"dsn": "https://publickey@example.ingest.sentry.io/123"}, "admin")
    registry_obj.enable("sentry", True, "admin")
    captured = []
    registry_obj._send_sentry = lambda message, exception_type, send_test_event=False: captured.append((message, exception_type)) or True
    def fail():
        raise RuntimeError("boom for person@example.test")
    client.app.add_api_route("/cloud-test-unhandled", fail)
    from fastapi.testclient import TestClient
    with TestClient(client.app, base_url="http://testserver", raise_server_exceptions=False) as isolated:
        response = isolated.get("/cloud-test-unhandled")
    assert response.status_code == 500 and response.json() == {"detail": "internal server error"}
    assert captured and captured[0][0] == "Unhandled server exception"
    assert "person@example.test" not in captured[0][0]




