"""End-to-end demo: the real FastAPI app driven through TestClient against fake (fictional) providers.

Nothing here touches the network: ``tests/fakes.py`` emulates Gmail, Microsoft Graph, GitHub, LinkedIn and the LLM.
Every flow also asserts that nothing was written to an external account without explicit ``confirm: true``.
"""
from __future__ import annotations

import json
import time
from email.utils import formatdate
from urllib.parse import parse_qs, urlparse

import pytest
from fastapi.testclient import TestClient

from careeros import enrich, tenancy
from careeros.api.app import create_app
from careeros.config import Config
from careeros.util import now_iso

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
from fakes import FakeWorld, install_fake_llm  # noqa: E402

PW = "correct horse battery"


@pytest.fixture()
def world(monkeypatch):
    return FakeWorld().install(monkeypatch)


@pytest.fixture()
def llm(monkeypatch):
    return install_fake_llm(monkeypatch)


@pytest.fixture()
def client(tmp_path, world, llm):
    cfg = Config(home=tmp_path, host="127.0.0.1", port=0)
    with TestClient(create_app(cfg, start_worker=False), base_url="http://testserver") as c:
        assert c.post("/api/setup", json={"username": "admin", "password": PW}).status_code == 200
        login = c.post("/api/login", json={"username": "admin", "password": PW})
        assert login.status_code == 200
        c.headers["X-CSRF-Token"] = login.json()["csrf"]
        db = c.app.state.db
        now = now_iso()
        with tenancy.as_owner(login.json()["user"]["id"]):
            for kind, subject, body in (("experience", "Backend Engineer at Acme Logistics", "Built Python APIs for internal teams"),
                                        ("skill", "Python", "Production Python")):
                db.execute("INSERT INTO candidate_facts (kind,subject,body,level,status,created_at) VALUES (?,?,?,?,?,?)",
                           (kind, subject, body, "production", "verified", now))
            yield c


def oauth_round_trip(c, start_path, callback_path, code="fake-auth-code"):
    """Start a provider connect, then play the browser's redirect back to the callback with a fake code."""
    started = c.post(start_path)
    assert started.status_code == 200, started.text
    url = started.json()["authorization_url"]
    state = parse_qs(urlparse(url).query)["state"][0]
    back = c.get(callback_path, params={"state": state, "code": code}, follow_redirects=False)
    assert back.status_code == 303, back.text
    return url, state


def connect_gmail(c):
    assert c.put("/api/admin/mail-oauth", json={"gmail": "fake-google-client.apps.example", "microsoft": "fake-ms-client-id"}).status_code == 200
    url, _ = oauth_round_trip(c, "/api/mail/gmail/connect?access=full", "/api/mail/oauth/gmail/callback")
    return url


# ---------------------------------------------------------------- mail
def test_gmail_flow_list_read_ai_reply_send_triage_archive(client, world, llm):
    assert next(p for p in client.get("/api/mail/status").json() if p["provider"] == "gmail")["configured"] is False
    url = connect_gmail(client)
    query = parse_qs(urlparse(url).query)
    assert urlparse(url).hostname == "accounts.google.com" and query["code_challenge_method"] == ["S256"]
    status = next(p for p in client.get("/api/mail/status").json() if p["provider"] == "gmail")
    assert status["connected"] and status["can_write"]

    interview = world.add_gmail("Morgan Lee <morgan.lee@globex.example>", "Interview invitation",
                                "Hi Jordan, can we talk on Thursday about the backend role?")
    news = world.add_gmail("Weekly Digest <news@jobs.example>", "Weekly newsletter digest", "Ten jobs you may like")

    listing = client.get("/api/mail/gmail/messages").json()["messages"]
    assert {m["id"] for m in listing} == {interview, news}
    msg = client.get("/api/mail/gmail/message", params={"id": interview}).json()
    assert "Thursday" in msg["body_text"] and msg["sender"].startswith("Morgan Lee")

    draft = client.post("/api/mail/gmail/ai/reply", json={"id": interview, "instruction": "accept Thursday"}).json()
    assert "Thursday" in draft["body"] and draft["reply_to_id"] == interview
    assert world.writes == [], "AI draft must not write anything externally"

    payload = {"to": draft["to"], "subject": draft["subject"], "body": draft["body"], "reply_to_id": interview}
    assert client.post("/api/mail/gmail/send", json=payload).status_code == 400
    assert world.gmail_sent == []
    sent = client.post("/api/mail/gmail/send", json={**payload, "confirm": True})
    assert sent.status_code == 200, sent.text
    assert len(world.gmail_sent) == 1
    assert "morgan.lee@globex.example" in world.gmail_sent[0]["to"]
    assert world.gmail_sent[0]["in_reply_to"] == f"<{interview}@mail.example>"

    triage = {i["id"]: i for i in client.post("/api/mail/gmail/ai/triage", json={}).json()["items"]}
    assert triage[interview]["action"] == "reply" and triage[interview]["priority"] == "high"
    assert triage[news]["action"] == "archive"

    before = len(world.writes)
    assert client.post("/api/mail/gmail/modify", json={"id": news, "action": "archive"}).json()["ok"] is True
    assert "INBOX" not in world.gmail[news]["labels"] and len(world.writes) == before + 1
    assert [m["id"] for m in client.get("/api/mail/gmail/messages", params={"folder": "archive"}).json()["messages"]] == [news]


def test_gmail_draft_and_audit_never_contains_body(client, world):
    connect_gmail(client)
    mid = world.add_gmail("Morgan Lee <morgan.lee@globex.example>", "Hello", "Secret body text")
    r = client.post("/api/mail/gmail/send", json={"to": "morgan.lee@globex.example", "subject": "Hi", "body": "UNIQUE-BODY-123",
                                                    "confirm": True})
    assert r.status_code == 200
    rows = client.app.state.db.query("SELECT detail FROM audit_events WHERE action='mail.send'")
    assert rows and all("UNIQUE-BODY-123" not in (row["detail"] or "") for row in rows)
    assert mid in world.gmail


def test_microsoft_flow_list_read_send_archive(client, world):
    assert client.put("/api/admin/mail-oauth", json={"gmail": "g", "microsoft": "fake-ms-client-id"}).status_code == 200
    url, _ = oauth_round_trip(client, "/api/mail/microsoft/connect?access=full", "/api/mail/oauth/microsoft/callback")
    assert urlparse(url).hostname == "login.microsoftonline.com"
    mid = world.add_graph("Riley Chen", "riley.chen@initech.example", "Offer details", "We would like to discuss an offer.")
    listing = client.get("/api/mail/microsoft/messages").json()["messages"]
    assert [m["id"] for m in listing] == [mid]
    assert "offer" in client.get("/api/mail/microsoft/message", params={"id": mid}).json()["body_text"]
    assert world.writes == []

    assert client.post("/api/mail/microsoft/send", json={"to": ["riley.chen@initech.example"], "subject": "Re", "body": "Thanks",
                                                          "reply_to_id": mid}).status_code == 400
    assert world.graph_sent == []
    ok = client.post("/api/mail/microsoft/send", json={"to": ["riley.chen@initech.example"], "subject": "Re: Offer details",
                                                         "body": "Thanks", "reply_to_id": mid, "confirm": True})
    assert ok.status_code == 200, ok.text
    assert world.graph_sent[-1]["subject"] == "Re: Offer details" and world.graph_sent[-1]["body"] == "Thanks"
    assert client.post("/api/mail/microsoft/modify", json={"id": mid, "action": "archive"}).json()["ok"] is True
    assert world.graph[mid]["folder"] == "archive"


# ---------------------------------------------------------------- github
def test_github_device_flow_profile_readme_topics_optimizer(client, world, llm):
    assert client.put("/api/admin/github-oauth", json={"client_id": "fake-gh-client"}).status_code == 200
    started = client.post("/api/github/device/start", json={}).json()
    assert started["user_code"] == "WXYZ-1234"
    assert client.post("/api/github/device/poll", json={"handle": started["handle"]}).json()["status"] == "pending"
    world.gh_device_approved = True
    assert client.post("/api/github/device/poll", json={"handle": started["handle"]}).json()["status"] == "connected"
    status = client.get("/api/github/status").json()
    assert status["connected"] and status["login"] == "jordan-rivera-dev" and status["can_write_repos"]
    assert "gho_fakeDeviceToken" not in json.dumps(status)
    assert client.get("/api/github/profile").json()["name"] == "Jordan Rivera"
    assert {r["full_name"] for r in client.get("/api/github/repos").json()} == {
        "jordan-rivera-dev/route-planner", "jordan-rivera-dev/acme-dashboard"}

    opt = client.post("/api/github/ai/optimize", json={"goal": "backend roles"}).json()
    assert opt["bio"].startswith("Backend engineer") and len(opt["bio"]) <= 160
    assert [r["full_name"] for r in opt["repos"]] == ["jordan-rivera-dev/acme-dashboard"]  # foreign repo dropped
    assert opt["repos"][0]["topics"] == ["dashboard", "javascript", "data-viz"]
    assert opt["current"]["profile_repo_exists"] is False
    assert world.writes == [], "optimizer is read-only"

    # profile edit
    assert client.patch("/api/github/profile", json={"bio": opt["bio"]}).status_code == 400
    assert world.writes == []
    updated = client.patch("/api/github/profile", json={"bio": opt["bio"], "confirm": True})
    assert updated.status_code == 200 and world.gh_user["bio"] == opt["bio"]

    # profile README: creates <login>/<login> and commits README.md
    assert client.put("/api/github/readme", json={"profile": True, "content": opt["profile_readme"]}).status_code == 400
    assert not world.writes_to("/contents/")
    committed = client.put("/api/github/readme", json={"profile": True, "content": opt["profile_readme"], "confirm": True,
                                                       "message": "Update profile README"})
    assert committed.status_code == 200, committed.text
    stored = world.gh_files[("jordan-rivera-dev/jordan-rivera-dev", "README.md")]
    assert stored["content"] == opt["profile_readme"] and stored["message"] == "Update profile README"

    # repo README (sha-checked update) + topics + description
    r = client.put("/api/github/readme", json={"repo": "jordan-rivera-dev/route-planner", "content": "# route-planner\nNew.", "confirm": True})
    assert r.status_code == 200, r.text
    assert world.gh_files[("jordan-rivera-dev/route-planner", "README.md")]["content"].endswith("New.")
    sug = opt["repos"][0]
    assert client.patch("/api/github/repos", json={"repo": sug["full_name"], "topics": sug["topics"]}).status_code == 400
    assert world.gh_repos[sug["full_name"]]["topics"] == []
    ok = client.patch("/api/github/repos", json={"repo": sug["full_name"], "topics": sug["topics"],
                                                "description": sug["description"], "confirm": True})
    assert ok.status_code == 200, ok.text
    assert world.gh_repos[sug["full_name"]]["topics"] == ["dashboard", "javascript", "data-viz"]
    assert world.gh_repos[sug["full_name"]]["description"] == sug["description"]
    audit = [r["action"] for r in client.app.state.db.query("SELECT action FROM audit_events")]
    assert {"github.profile.update", "github.readme.commit", "github.repo.update"} <= set(audit)


def test_github_pat_connect(client, world):
    r = client.post("/api/github/token", json={"token": "ghp_fakePersonalToken"})
    assert r.status_code == 200 and r.json()["login"] == "jordan-rivera-dev"
    assert "ghp_fakePersonalToken" not in json.dumps(client.get("/api/github/status").json())


# ---------------------------------------------------------------- linkedin
def test_linkedin_oauth_optimize_and_post_requires_confirm(client, world, llm):
    assert client.put("/api/admin/linkedin-oauth", json={"client_id": "fake-li-client", "client_secret": "fake-li-secret-xyz"}).status_code == 200
    assert client.get("/api/linkedin/status").json()["configured"] is True
    url, _ = oauth_round_trip(client, "/api/linkedin/connect", "/api/linkedin/oauth/callback")
    assert urlparse(url).hostname == "www.linkedin.com"
    status = client.get("/api/linkedin/status").json()
    assert status["connected"] and status["can_post"] and status["name"] == "Jordan Rivera"
    assert "fake-li-access" not in json.dumps(status)

    opt = client.post("/api/linkedin/ai/optimize", json={"target_role": "Backend Engineer"}).json()
    assert opt["skills"] == ["Python"]
    assert any("Underwater" in w for w in opt["warnings"])
    assert opt["experience"][0]["fact_id"] == 1
    post = client.post("/api/linkedin/ai/post", json={"topic": "Python APIs"}).json()
    assert world.li_posts == []

    assert client.post("/api/linkedin/post", json={"text": post["text"]}).status_code == 400
    assert world.li_posts == []
    done = client.post("/api/linkedin/post", json={"text": post["text"], "confirm": True, "visibility": "PUBLIC"})
    assert done.status_code == 200, done.text
    assert done.json()["id"].startswith("urn:li:share:") and "linkedin.com/feed/update/" in done.json()["url"]
    assert len(world.li_posts) == 1 and "\\#python" in world.li_posts[0]["commentary"]
    assert world.li_posts[0]["author"] == "urn:li:person:li-sub-8842"


# ---------------------------------------------------------------- outreach
def test_outreach_enrich_draft_send_and_reply_stops_sequence(client, world, llm, monkeypatch):
    connect_gmail(client)
    monkeypatch.setattr(enrich, "resolve_mx", lambda domain: ["mx.acme.example"])
    page = "<html><title>Acme Robotics</title><p>Talent: Priya Nair priya.nair@acme.example</p></html>"
    monkeypatch.setattr(enrich, "_default_fetch", lambda: (lambda url: page))

    c = client.post("/api/contacts", json={"name": "Priya Nair", "title": "Technical Recruiter", "company": "Acme Robotics",
                                           "company_domain": "acme.example"}).json()
    assert not c["email"]
    enriched = client.post("/api/enrich/waterfall", json={"contact_id": c["id"]}).json()
    assert enriched["email"] == "priya.nair@acme.example" and enriched["applied"] is True
    assert client.get(f"/api/contacts/{c['id']}").json()["email_status"] in ("confirmed", "mx_ok")

    seq = client.get("/api/sequences").json()["sequences"][0]
    item = client.post("/api/outreach/start", json={"contact_id": c["id"], "sequence_id": seq["id"], "provider": "gmail"}).json()
    assert item["status"] == "awaiting_approval" and "Python APIs" in item["body"]
    assert world.gmail_sent == [] and world.writes == []

    assert client.post(f"/api/outreach/{item['id']}/send", json={}).status_code == 400
    assert world.gmail_sent == []
    sent = client.post(f"/api/outreach/{item['id']}/send", json={"confirm": True})
    assert sent.status_code == 200, sent.text
    assert sent.json()["status"] == "sent" and sent.json()["due_at"]
    assert len(world.gmail_sent) == 1 and "priya.nair@acme.example" in world.gmail_sent[0]["to"]

    # the follow-up is due, then Priya replies before it is drafted
    client.app.state.db.execute("UPDATE outreach SET due_at='2000-01-01T00:00:00Z' WHERE id=?", (item["id"],))
    reply_id = world.add_gmail("Priya Nair <priya.nair@acme.example>", "Re: Question about the Python API role",
                               "Sure, can you call me Tuesday?", date=formatdate(time.time() + 120))
    checked = client.post("/api/outreach/check-replies", json={"provider": "gmail"}).json()
    assert checked["replied"] == [c["id"]] and checked["drafted"] == []
    rows = client.get("/api/outreach", params={"contact_id": c["id"]}).json()["items"]
    assert [r["status"] for r in rows] == ["replied"] and rows[0]["due_at"] is None
    assert client.get("/api/outreach/stats").json()["awaiting_approval"] == 0

    draft = client.post(f"/api/outreach/{item['id']}/reply-draft", json={"message_id": reply_id})
    assert draft.status_code == 200, draft.text
    assert len(world.gmail_sent) == 1, "reply drafting must not send"


# ---------------------------------------------------------------- copilot / status
def test_copilot_chat_tool_loop_allowlist_and_no_side_effects(client, world, llm):
    db = client.app.state.db
    now = now_iso()
    db.execute("INSERT INTO jobs (id,provider,tenant,external_id,title,company,location,remote,url,apply_url,description,"
               "content_hash,first_seen_at,last_seen_at) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
               (1, "test", "acme", "1", "Senior Python API Engineer", "Acme Logistics", "Remote", 1, "https://acme.example/j/1",
                "https://acme.example/apply/1", "Remote Python and APIs role.", "h1", now, now))
    db.execute("INSERT INTO job_scores (owner_id,job_id,score,verdict,breakdown,formula_version,scored_at) "
               "VALUES (current_owner(),?,?,?,?,?,?)",
               (1, 82, "strong", json.dumps({"parts": []}), "2", now))
    out = client.post("/api/copilot/chat", json={"message": "Find me Python jobs"}).json()
    assert out["tools"] == ["search_jobs"] and out["tool_rounds"] == 1
    assert "#1" in out["reply"]
    assert out["actions"] == [{"type": "prepare_application", "job_id": 1}]  # wire_money proposal dropped
    assert db.one("SELECT COUNT(*) n FROM applications")["n"] == 0
    assert world.writes == []
    hist = client.get("/api/copilot/history").json()
    assert [m["role"] for m in hist["messages"]] == ["user", "assistant"]
    assert llm.purposes().count("copilot_chat") == 2


def test_status_live_reflects_connections_and_expiry(client, world):
    connect_gmail(client)
    assert client.put("/api/admin/linkedin-oauth", json={"client_id": "fake-li-client", "client_secret": "fake-li-secret-xyz"}).status_code == 200
    oauth_round_trip(client, "/api/linkedin/connect", "/api/linkedin/oauth/callback")
    live = client.get("/api/status/live")
    assert live.status_code == 200
    body = live.json()
    assert "funnel" in body and "attention" in body
    assert not [a for a in body["attention"] if a["kind"] == "sign_in"]

    li = client.app.state.linkedin
    token = json.loads(li.vault.get("linkedin:1"))
    token["expires_at"] = time.time() - 10
    li.vault.put("linkedin:1", "linkedin", json.dumps(token), "test")
    attention = client.get("/api/status/live").json()["attention"]
    assert any(a["kind"] == "sign_in" and "LinkedIn" in a["summary"] for a in attention)
    assert client.get("/api/status/live", params={"since": "garbage"}).status_code in (200, 400)
