from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone

import pytest
from fastapi.testclient import TestClient

from careeros import copilot
from careeros import tenancy
from careeros.api.app import create_app
from careeros.config import Config
from careeros.util import now_iso

PW = "correct horse battery"
MODEL = {"model": "mock-model", "provider_id": "mock", "provider": "mock"}


@pytest.fixture()
def client(tmp_path):
    cfg = Config(home=tmp_path, host="127.0.0.1", port=0)
    with TestClient(create_app(cfg, start_worker=False), base_url="http://testserver") as c:
        c.post("/api/setup", json={"username": "admin", "password": PW})
        r = c.post("/api/login", json={"username": "admin", "password": PW})
        c.headers["X-CSRF-Token"] = r.json()["csrf"]
        with tenancy.as_owner(r.json()["user"]["id"]):
            yield c


def add_job(db, job_id=1, title="Senior Python API Engineer", description="Remote Python and APIs role."):
    now = now_iso()
    db.execute("INSERT INTO jobs (id,provider,tenant,external_id,title,company,location,remote,url,apply_url,description,"
               "content_hash,first_seen_at,last_seen_at) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
               (job_id, "test", "acme", str(job_id), title, "Acme", "Remote", 1, "https://example.test/job",
                "https://example.test/apply", description, f"hash-{job_id}", now, now))
    db.execute("INSERT INTO job_scores (owner_id,job_id,score,verdict,breakdown,formula_version,scored_at) VALUES (current_owner(),?,?,?,?,?,?)",
               (job_id, 82, "strong", json.dumps({"parts": []}), "2", now))
    return job_id


def add_fact(db, kind="skill", subject="Python", body="Built Python APIs for internal teams"):
    return db.execute("INSERT INTO candidate_facts (kind,subject,body,level,status,created_at) VALUES (?,?,?,?,?,?)",
                      (kind, subject, body, "production", "verified", now_iso()))


def test_chat_tool_allowlist_and_unknown_tools_are_ignored(client, monkeypatch):
    db = client.app.state.db
    job_id = add_job(db)
    calls = []
    responses = [
        ({"reply": "Searching now.", "tool_calls": [
            {"tool": "search_jobs", "args": {"q": "Python"}},
            {"tool": "prepare_application", "args": {"job_id": job_id}},
            {"tool": "drop_database", "args": {}}]}, MODEL),
        ({"reply": "Job #1 is the strongest match.", "tool_calls": []}, MODEL),
    ]

    def fake(*args, **kwargs):
        calls.append(args[3])
        return responses.pop(0)

    monkeypatch.setattr(copilot, "complete_json", fake)
    out = client.post("/api/copilot/chat", json={"message": "Find my best Python jobs", "thread": "demo"})
    assert out.status_code == 200
    data = out.json()
    assert data["tools"] == ["search_jobs"]
    assert data["tool_rounds"] == 1
    assert "job #1" in data["reply"].lower()
    assert client.app.state.db.one("SELECT id FROM applications WHERE job_id=?", (job_id,)) is None
    assert len(calls) == 2
    assert len(client.get("/api/copilot/history?thread=demo").json()["messages"]) == 2


def test_chat_caps_read_only_tool_rounds(client, monkeypatch):
    db = client.app.state.db
    add_job(db)
    count = {"llm": 0, "tool": 0}

    def fake(*args, **kwargs):
        count["llm"] += 1
        return ({"reply": f"Round {count['llm']}", "tool_calls": [{"tool": "insights", "args": {}}]}, MODEL)

    def tool(*args):
        count["tool"] += 1
        return {"demand": [], "gaps": [], "verdicts": [], "funnel": []}

    monkeypatch.setattr(copilot, "complete_json", fake)
    monkeypatch.setitem(copilot.READ_TOOLS, "insights", tool)
    out = client.post("/api/copilot/chat", json={"message": "What is trending?"})
    assert out.status_code == 200
    assert count == {"llm": 5, "tool": 4}
    assert out.json()["tool_rounds"] == 4
    assert "four read-only lookup rounds" in out.json()["reply"]


def test_live_tailoring_rejects_bullets_without_verified_fact_ids(client, monkeypatch):
    db = client.app.state.db
    job_id = add_job(db)
    add_fact(db, "experience", "Backend Engineer at Acme", "Built Python APIs for internal teams")
    add_fact(db)
    monkeypatch.setattr(copilot, "complete_json", lambda *a, **k: ({
        "sections": [{"title": "Leadership", "bullets": [{"text": "I led a team of 20 engineers", "fact_ids": []}]}]
    }, MODEL))
    out = client.post("/api/copilot/tailor/live", json={"job_id": job_id, "instruction": "Emphasise leadership"})
    assert out.status_code == 200
    result = out.json()
    assert result["evidence_ok"] is False
    assert any("without fact IDs" in item for item in result["warnings"])
    assert all(bullet["fact_ids"] for section in result["sections"] for bullet in section["bullets"])


def test_live_status_redacts_secrets_and_message_bodies(client):
    db = client.app.state.db
    now = now_iso()
    secret = "unique-secret-should-never-leak"
    body = "private outreach message body should never leak"
    db.execute("INSERT INTO audit_events (at,actor,action,entity,entity_id,detail) VALUES (?,?,?,?,?,?)",
               (now, "admin", "outreach.send", "outreach", "3", json.dumps({"secret": secret, "body": body})))
    db.execute("INSERT INTO worker_jobs (kind,payload,status,run_after,result,created_at,finished_at) "
               "VALUES (?,?,?,?,?,?,?)", ("test", json.dumps({"token": secret}), "done", now,
                                            json.dumps({"body": body}), now, now))
    db.execute("INSERT INTO llm_calls (at,purpose,provider_id,provider,model,ok,error) VALUES (?,?,?,?,?,?,?)",
               (now, "test", "local", "local", "test-model", 0, secret))
    db.execute("INSERT INTO contacts (name,created_at,updated_at) VALUES (?,?,?)", ("Test", now, now))
    contact_id = db.one("SELECT id FROM contacts ORDER BY id DESC LIMIT 1")["id"]
    db.execute("INSERT INTO outreach (contact_id,status,subject,body,created_at,updated_at) VALUES (?,?,?,?,?,?)",
               (contact_id, "sent", secret, body, now, now))
    response = client.get("/api/status/live")
    assert response.status_code == 200
    serialized = response.text
    assert secret not in serialized
    assert body not in serialized
    assert response.json()["activity"]


def test_status_since_filters_incremental_activity(client):
    db = client.app.state.db
    old = (datetime.now(timezone.utc) - timedelta(hours=2)).strftime("%Y-%m-%dT%H:%M:%S.%fZ")
    new = now_iso()
    db.execute("INSERT INTO audit_events (at,actor,action,entity,entity_id,detail) VALUES (?,?,?,?,?,?)",
               (old, "admin", "old.event", "", "", "{}"))
    db.execute("INSERT INTO audit_events (at,actor,action,entity,entity_id,detail) VALUES (?,?,?,?,?,?)",
               (new, "admin", "new.event", "", "", "{}"))
    since = (datetime.now(timezone.utc) - timedelta(minutes=30)).isoformat()
    response = client.get("/api/status/live", params={"since": since})
    assert response.status_code == 200
    summaries = [event["summary"] for event in response.json()["activity"]]
    assert "new · event" in summaries
    assert "old · event" not in summaries


def test_resume_save_route_requires_confirmation_and_validation(client):
    db = client.app.state.db
    job_id = add_job(db)
    fact_id = add_fact(db)
    content = {"headline": "Resume", "skills": [fact_id], "sections": [{"title": "Experience", "bullets": [
        {"text": "Built Python APIs for internal teams", "fact_ids": [fact_id]}]}]}
    no_confirm = client.post("/api/copilot/tailor/save", json={"job_id": job_id, "content": content})
    assert no_confirm.status_code == 400
    saved = client.post("/api/copilot/tailor/save", json={"job_id": job_id, "content": content, "confirm": True})
    assert saved.status_code == 200
    assert saved.json()["valid"] is True
    assert client.get(f"/api/resumes/{saved.json()['id']}").json()["job_id"] == job_id


def test_second_user_cannot_see_chat_scores_or_mail_state(client, monkeypatch):
    db = client.app.state.db
    job_id = add_job(db)
    monkeypatch.setattr(copilot, "complete_json", lambda *a, **k: ({"reply": "Private note.", "tool_calls": []}, MODEL))
    assert client.post("/api/copilot/chat", json={"message": "hello", "thread": "t"}).status_code == 200
    admin_id = tenancy.owner()
    client.app.state.mail.vault.put(f"mail:gmail:{admin_id}", "gmail", json.dumps(
        {"access_token": "a", "refresh_token": "r", "scope": "x", "expires_at": 9e12}), "t")
    assert client.post("/api/users", json={"username": "second", "password": "another long passphrase",
                                            "role": "operator"}).status_code == 200
    with TestClient(client.app, base_url="http://testserver") as other:
        login = other.post("/api/login", json={"username": "second", "password": "another long passphrase"})
        other.headers["X-CSRF-Token"] = login.json()["csrf"]
        assert other.get("/api/copilot/history?thread=t").json()["messages"] == []
        assert other.delete("/api/copilot/history?thread=t&confirm=true").json()["deleted"] == 0
        found = copilot.search_jobs  # tool output is scoped by the signed-in user's own scores
        with tenancy.as_owner(login.json()["user"]["id"]):
            assert found(db, {"q": "Python"})["jobs"][0]["score"] is None
            assert copilot.pipeline_summary(db)["matched_jobs"] == 0
        gmail = next(r for r in other.get("/api/mail/status").json() if r["provider"] == "gmail")
        assert not gmail.get("connected")
        assert other.delete("/api/mail/gmail/connection").status_code == 200
    assert len(client.get("/api/copilot/history?thread=t").json()["messages"]) == 2
    mine = next(r for r in client.get("/api/mail/status").json() if r["provider"] == "gmail")
    assert mine.get("connected")
    assert job_id == 1
