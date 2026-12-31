import pytest
from fastapi.testclient import TestClient

from careeros import assist
from careeros import tenancy
from careeros.api.app import create_app
from careeros.config import Config
from careeros.db import Database

PW = "correct horse battery"
MODEL = {"model": "m", "provider_id": "primary"}


@pytest.fixture()
def db(tmp_path):
    d = Database(tmp_path / "t.db")
    uid = d.execute("INSERT INTO users (username, password_hash, role, created_at) VALUES ('owner','x','admin','x')")
    with tenancy.as_owner(uid):
        yield d


@pytest.fixture()
def client(tmp_path):
    cfg = Config(home=tmp_path, host="127.0.0.1", port=0)
    with TestClient(create_app(cfg, start_worker=False), base_url="http://testserver") as c:
        c.post("/api/setup", json={"username": "admin", "password": PW})
        r = c.post("/api/login", json={"username": "admin", "password": PW})
        c.headers["X-CSRF-Token"] = r.json()["csrf"]
        with tenancy.as_owner(r.json()["user"]["id"]):
            yield c


def test_check_claims_flags_unverified_skills_and_numbers():
    facts = "[1] experience: Backend engineer at Acme (2019 – present) — Built Python APIs for 3 teams"
    assert assist.check_claims("I build Python APIs with 3 teams since 2019", facts) == []
    warnings = assist.check_claims("Expert in Kubernetes, cut costs by 40%", facts)
    assert any("kubernetes" in w.lower() for w in warnings)
    assert any("'40'" in w for w in warnings)


def test_plan_actions_keeps_only_allowed_actions_on_known_targets(db, monkeypatch):
    raw = {"summary": "ok", "actions": [
        {"type": "reply", "message_id": "m1", "instruction": "accept", "reason": "interview"},
        {"type": "archive", "message_id": "unknown", "reason": "not listed"},
        {"type": "forward_all", "message_id": "m1", "reason": "not allowed"},
        {"type": "trash", "message_id": "m2", "reason": "spam"}]}
    monkeypatch.setattr(assist, "complete_json", lambda *a, **k: (raw, MODEL))
    messages = [{"id": "m1", "sender": "hr@acme.test", "subject": "Interview"}, {"id": "m2", "sender": "x", "subject": "Promo"}]
    out = assist.plan_actions(db, None, "mail", "handle my inbox", {"messages": messages})
    assert [(a["type"], a["message_id"]) for a in out["actions"]] == [("reply", "m1"), ("trash", "m2")]
    assert "Interview" in out["actions"][0]["message_label"]

    raw = {"actions": [{"type": "set_topics", "repo": "me/app", "topics": ["Machine Learning", "!!"]},
                       {"type": "set_topics", "repo": "other/repo", "topics": ["x"]},
                       {"type": "delete_repo", "repo": "me/app"}]}
    monkeypatch.setattr(assist, "complete_json", lambda *a, **k: (raw, MODEL))
    out = assist.plan_actions(db, None, "github", "tag repos", {"profile": {}, "repos": [{"full_name": "me/app"}]})
    assert out["actions"] == [{"type": "set_topics", "repo": "me/app", "topics": ["machine-learning"], "reason": ""}]


def test_triage_drops_unknown_ids_and_never_trashes_job_mail(db, monkeypatch):
    raw = {"items": [{"id": "a", "category": "interview", "priority": "high", "action": "trash", "reason": "r"},
                     {"id": "zzz", "category": "offer", "action": "reply"},
                     {"id": "b", "category": "weird", "priority": "urgent", "action": "explode"}]}
    monkeypatch.setattr(assist, "complete_json", lambda *a, **k: (raw, MODEL))
    out = assist.mail_triage(db, None, [{"id": "a"}, {"id": "b"}])
    assert out["items"] == [
        {"id": "a", "category": "interview", "action": "none", "priority": "high", "reason": "r"},
        {"id": "b", "category": "other", "action": "none", "priority": "normal", "reason": ""}]


def test_external_writes_require_explicit_confirmation(client):
    assert client.post("/api/mail/gmail/send", json={"to": "a@b.test", "subject": "s", "body": "b"}).status_code == 400
    assert client.patch("/api/github/profile", json={"bio": "hi"}).status_code == 400
    assert client.patch("/api/github/repos", json={"repo": "me/app", "description": "d"}).status_code == 400
    assert client.put("/api/github/readme", json={"profile": True, "content": "x"}).status_code == 400
    assert client.post("/api/linkedin/post", json={"text": "hello", "confirm": "yes"}).status_code == 400
    assert client.post("/api/github/profile", json={}).status_code == 405


def test_connector_app_config_keeps_secret_in_vault(client):
    r = client.put("/api/admin/linkedin-oauth", json={"client_id": "86abc", "client_secret": "s3cr3t-value"})
    assert r.status_code == 200
    cfg = client.get("/api/admin/connectors").json()
    assert cfg["linkedin"] == {"client_id": "86abc", "has_secret": True,
                               "redirect_uri": cfg["linkedin"]["redirect_uri"]}
    assert cfg["linkedin"]["redirect_uri"].endswith("/api/linkedin/oauth/callback")
    assert "s3cr3t-value" not in client.get("/api/admin/connectors").text
    assert "s3cr3t-value" not in client.get("/api/settings").text
    assert client.get("/api/linkedin/status").json()["configured"] is True
    assert client.put("/api/admin/github-oauth", json={"client_id": "Ov23abc"}).status_code == 200
    assert client.get("/api/github/status").json() == {**client.get("/api/github/status").json(), "configured": True, "connected": False}

    no_csrf = TestClient(client.app, base_url="http://testserver", cookies=client.cookies)
    assert no_csrf.put("/api/admin/github-oauth", json={"client_id": "x"}).status_code == 403
