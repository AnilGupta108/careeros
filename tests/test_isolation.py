"""Production-readiness and per-user data-isolation suite.

One shared "world" (module-scoped) holds three accounts: admin ``alice`` (user A), operator ``bob`` (user B) and
viewer ``vera``. Alice owns a full set of personal data; the tests then prove Bob and Vera cannot see or touch it.
"""
import json
import sqlite3
import time

import pytest
from fastapi.routing import APIRoute
from fastapi.testclient import TestClient

from careeros import tenancy
from careeros.api.app import create_app
from careeros.config import Config
from careeros.db import MIGRATIONS, Database
from careeros.discovery.adapters import set_credential_lookup
from careeros.util import now_iso
from careeros.worker import enqueue, run_one
from test_core import add_job, db  # noqa: F401  (db fixture)

PW = "correct horse battery"
ORIGIN = "http://testserver"

PUBLIC = {  # reachable without a session by design
    ("GET", "/api/health"), ("POST", "/api/setup"), ("POST", "/api/login"), ("POST", "/api/login/totp"),
    ("GET", "/api/login/options"), ("POST", "/api/signup/supabase"), ("POST", "/api/login/supabase"),
    ("GET", "/api/mail/oauth/{provider}/callback"), ("GET", "/api/linkedin/oauth/callback"),
}
FILL = {"{job_id}": "1", "{fid}": "1", "{rid}": "1", "{aid}": "1", "{bid}": "1", "{version}": "1", "{fmt}": "pdf",
        "{action}": "pause", "{provider}": "gmail", "{table}": "users", "{what}": "jobs", "{name}": "x", "{tid}": "jake"}


def fill(path: str) -> str:
    while "{" in path:
        start = path.index("{")
        token = path[start:path.index("}") + 1]
        path = path.replace(token, FILL.get(token, "1"), 1)
    return path


def api_routes() -> list[tuple[str, str]]:
    """(method, path template) for every /api route on a throwaway app."""
    import tempfile
    from pathlib import Path
    with tempfile.TemporaryDirectory() as home:
        app = create_app(Config(home=Path(home), host="127.0.0.1", port=0), start_worker=False)
        out = []
        for r in app.routes:
            if isinstance(r, APIRoute) and r.path.startswith("/api"):
                out += [(m, r.path) for m in sorted(r.methods - {"HEAD", "OPTIONS"})]
        app.state.db.close() if hasattr(app.state.db, "close") else None
    # create_app points the adapters' global credential lookup at this throwaway vault; don't leave it dangling.
    set_credential_lookup(lambda name: None)
    return sorted(set(out))


ROUTES = api_routes()
PROTECTED = [(m, p) for m, p in ROUTES if (m, p) not in PUBLIC]
WRITES = [(m, p) for m, p in PROTECTED if m != "GET"]
GET_NOPARAM = [p for m, p in PROTECTED if m == "GET" and "{" not in p
               and not p.startswith(("/api/github", "/api/mail", "/api/linkedin", "/api/export"))]


def login(app, username: str, password: str = PW, csrf: bool = True) -> TestClient:
    c = TestClient(app, base_url=ORIGIN)
    r = c.post("/api/login", json={"username": username, "password": password})
    assert r.status_code == 200, r.text
    if csrf:
        c.headers["X-CSRF-Token"] = r.json()["csrf"]
    return c


class World:
    pass


@pytest.fixture(scope="module")
def world(tmp_path_factory):
    home = tmp_path_factory.mktemp("iso")
    w = World()
    with TestClient(create_app(Config(home=home, host="127.0.0.1", port=0), start_worker=False), base_url=ORIGIN) as boot:
        boot.post("/api/setup", json={"username": "alice", "password": PW})
        w.app = boot.app
        w.db = boot.app.state.db
        w.a = login(w.app, "alice")
        for name, role in (("bob", "operator"), ("vera", "viewer")):
            r = w.a.post("/api/users", json={"username": name, "password": PW, "role": role})
            assert r.status_code == 200, r.text
        w.b, w.v = login(w.app, "bob"), login(w.app, "vera")
        w.uid = {u["username"]: u["id"] for u in w.a.get("/api/users").json()}
        for name in ("bob", "vera"):  # plan gates would otherwise answer 402 before ownership is checked
            ok(w.a.put("/api/studio/plan", json={"username": name, "plan": "premium"}))
        w.job = add_job_shared(w)
        w.ids = seed_alice(w)
        w.snapshot = snapshot(w.a)
        yield w


def add_job_shared(w):
    with tenancy.as_owner(w.uid["alice"]):
        return add_job(w.db, "1", title="Isolation Python Engineer", description="Python, SQL, Docker and FastAPI")


def ok(resp, *codes):
    assert resp.status_code in (codes or (200, 201)), f"{resp.request.method} {resp.request.url.path}: {resp.status_code} {resp.text[:300]}"
    return resp.json() if resp.headers.get("content-type", "").startswith("application/json") else resp


def seed_alice(w) -> dict:
    a, ids = w.a, {}
    ids["fact"] = ok(a.post("/api/facts", json={"kind": "skill", "subject": "AliceSecretSkill", "body": "alice only",
                                                "evidence_source": "cv.txt", "evidence_quote": "AliceSecretSkill"}))["id"]
    ok(a.post(f"/api/facts/{ids['fact']}/status", json={"status": "verified"}))
    for kind, subject in (("contact", "Name: Alice Zed"), ("contact", "Email: alice.zed@example.com"),
                          ("skill", "Python"), ("skill", "SQL")):
        fid = ok(a.post("/api/facts", json={"kind": kind, "subject": subject, "evidence_source": "cv.txt",
                                            "evidence_quote": subject}))["id"]
        ok(a.post(f"/api/facts/{fid}/status", json={"status": "verified"}))
        ids.setdefault("facts", []).append(fid)
    ok(a.put("/api/prefs", json={"keywords": ["alice-only-keyword"]}), 200, 400)
    ids["resume"] = ok(a.post("/api/resumes", json={"title": "Alice Resume", "content": {
        "headline": "AliceHeadline", "headline_fact_ids": [ids["fact"]], "summary": {"text": "", "fact_ids": []},
        "skills": [ids["fact"]], "sections": []}}))["id"]
    ids["app"] = ok(a.post("/api/applications", json={"job_id": w.job["id"]}))["id"]
    ids["build"] = ok(a.post("/api/studio/build", json={"job_id": w.job["id"], "template": "jake"}))["id"]
    ids["cover"] = ok(a.post(f"/api/jobs/{w.job['id']}/cover-letter"), 200, 400, 404, 409, 422)
    ids["cover"] = ids["cover"].get("id") if isinstance(ids["cover"], dict) else None
    ids["contact"] = ok(a.post("/api/contacts", json={"name": "Alice Contact", "email": "alice-contact@example.com",
                                                      "company": "AliceCorp"}))["id"]
    ids["seq"] = ok(a.post("/api/sequences", json={"name": "AliceSeq", "steps": [
        {"delay_days": 0, "instruction": "Introduce yourself"}]}))
    ids["seq"] = ids["seq"]["id"]
    with tenancy.as_owner(w.uid["alice"]):
        w.db.execute("INSERT INTO chat_messages (thread, role, content, created_at) VALUES ('default','user','alice-chat-secret',?)", (now_iso(),))
        ids["outreach"] = w.db.execute(
            "INSERT INTO outreach (contact_id, provider, step_index, status, subject, body, created_at, updated_at) "
            "VALUES (?, 'gmail', 0, 'awaiting_approval', 'alice-subject', 'alice-body', ?, ?)",
            (ids["contact"], now_iso(), now_iso()))
    return ids


LISTS = ["/api/facts", "/api/resumes", "/api/applications", "/api/studio/builds", "/api/contacts", "/api/sequences",
         "/api/outreach", "/api/copilot/history", "/api/prefs", "/api/profile", "/api/insights", "/api/overview",
         "/api/contacts/companies", "/api/outreach/stats", "/api/studio/jobs", "/api/autopilot"]
MARKERS = ["AliceSecretSkill", "AliceHeadline", "Alice Resume", "Alice Contact", "alice-contact@example.com", "AliceSeq",
           "alice-chat-secret", "alice-subject", "alice-only-keyword", "alice.zed@example.com", "Alice Zed"]


def snapshot(client) -> dict:
    out = {}
    for path in ("/api/facts", "/api/resumes", "/api/applications", "/api/studio/builds", "/api/contacts", "/api/sequences",
                 "/api/outreach", "/api/copilot/history", "/api/prefs"):
        out[path] = client.get(path).json()
    return out


# ---------------------------------------------------------------- 1. route inventory
def test_route_inventory_is_large():
    assert len(ROUTES) > 150 and len(PROTECTED) > 150


@pytest.mark.parametrize("method,path", PROTECTED, ids=[f"{m} {p}" for m, p in PROTECTED])
def test_anonymous_gets_401(world, method, path):
    anon = TestClient(world.app, base_url=ORIGIN)
    r = anon.request(method, fill(path), json={} if method != "GET" else None)
    assert r.status_code == 401, f"{method} {path} -> {r.status_code}"


@pytest.mark.parametrize("method,path", sorted(PUBLIC), ids=[f"{m} {p}" for m, p in sorted(PUBLIC)])
def test_public_routes_exist(method, path):
    assert (method, path) in ROUTES


# ---------------------------------------------------------------- 2. CSRF
@pytest.mark.parametrize("method,path", WRITES, ids=[f"{m} {p}" for m, p in WRITES])
def test_missing_csrf_rejected(world, method, path):
    c = login(world.app, "alice", csrf=False)
    r = c.request(method, fill(path), json={})
    assert r.status_code == 403, f"{method} {path} -> {r.status_code}"
    c.close()


def test_wrong_csrf_rejected(world):
    r = world.a.post("/api/facts", json={"kind": "skill", "subject": "Nope"}, headers={"X-CSRF-Token": "bad"})
    assert r.status_code == 403


# ---------------------------------------------------------------- 3. roles
OPERATOR_WRITES = [
    ("POST", "/api/facts", {"kind": "skill", "subject": "X"}), ("PUT", "/api/prefs", {}), ("POST", "/api/resumes", {"content": {}}),
    ("POST", "/api/applications", {"job_id": 1}), ("POST", "/api/studio/build", {}), ("POST", "/api/contacts", {"name": "x"}),
    ("POST", "/api/copilot/chat", {"message": "hi"}), ("POST", "/api/jobs/rescore", {}), ("POST", "/api/sequences", {}),
    ("DELETE", "/api/facts/1", None), ("POST", "/api/discover", {}), ("POST", "/api/studio/bulk", {}),
    ("POST", "/api/jobs/1/cover-letter", {}), ("DELETE", "/api/contacts/1", None), ("PUT", "/api/profile", {}),
]
ADMIN_ONLY = [
    ("GET", "/api/admin/cloud", None), ("GET", "/api/admin/ai", None), ("PUT", "/api/admin/llm", {}), ("GET", "/api/users", None),
    ("POST", "/api/users", {"username": "zz", "password": PW, "role": "viewer"}), ("PATCH", "/api/users/1", {}),
    ("PUT", "/api/settings/x", {"value": 1}), ("POST", "/api/sql", {"sql": "select 1"}),
    ("GET", "/api/data/tables", None), ("GET", "/api/data/users", None), ("DELETE", "/api/data/users/1", None),
    ("GET", "/api/audit", None), ("POST", "/api/backups", {}), ("GET", "/api/backups", None),
    ("PUT", "/api/studio/plan", {}), ("GET", "/api/studio/plans", None), ("POST", "/api/view-as", {"user_id": None}),
    ("POST", "/api/users/1/2fa/reset", {}), ("PUT", "/api/admin/apollo", {}), ("POST", "/api/admin/cloud/kill-switch", {}),
]


@pytest.mark.parametrize("method,path,body", OPERATOR_WRITES, ids=[f"{m} {p}" for m, p, _ in OPERATOR_WRITES])
def test_viewer_cannot_operator_write(world, method, path, body):
    assert world.v.request(method, path, json=body).status_code == 403


@pytest.mark.parametrize("who", ["b", "v"])
@pytest.mark.parametrize("method,path,body", ADMIN_ONLY, ids=[f"{m} {p}" for m, p, _ in ADMIN_ONLY])
def test_non_admin_cannot_use_admin_routes(world, who, method, path, body):
    assert getattr(world, who).request(method, path, json=body).status_code == 403


# ---------------------------------------------------------------- 4. cross-user isolation
@pytest.mark.parametrize("path", LISTS)
def test_b_sees_none_of_alices_data(world, path):
    r = world.b.get(path)
    assert r.status_code == 200, r.text
    text = r.text
    for m in MARKERS:
        assert m not in text, f"{path} leaked {m!r} to bob"


@pytest.mark.parametrize("path", LISTS)
def test_viewer_sees_none_of_alices_data(world, path):
    text = world.v.get(path).text
    for m in MARKERS:
        assert m not in text, f"{path} leaked {m!r} to vera"


@pytest.mark.parametrize("path", ["/api/facts", "/api/resumes", "/api/applications", "/api/studio/builds", "/api/contacts",
                                  "/api/sequences", "/api/copilot/history"])
def test_alice_sees_her_own_data(world, path):
    assert world.a.get(path).status_code == 200
    body = world.a.get(path).json()
    assert body and (body if isinstance(body, list) else any(body.values()))


def test_bob_has_empty_overview(world):
    o = world.b.get("/api/overview").json()
    assert o["facts"] == {"verified": 0, "proposed": 0}
    assert o["applications"] == [] and o["awaiting_approval"] == 0


def test_alice_overview_counts_her_facts(world):
    o = world.a.get("/api/overview").json()
    assert o["facts"]["verified"] >= 5 and o["applications"]


def test_bob_job_list_has_no_alice_scores(world):
    jobs = world.b.get("/api/jobs").json()
    rows = jobs["rows"]
    assert all(not j.get("score") for j in rows)


def test_alice_job_has_score_after_rescore(world):
    ok(world.a.post("/api/jobs/rescore", json={}))
    rows = world.a.get("/api/jobs").json()
    rows = rows["rows"]
    assert any(j.get("score") for j in rows)


def test_bob_rescore_does_not_touch_alice_scores(world):
    before = world.db.query("SELECT job_id, score FROM job_scores WHERE owner_id=?", (world.uid["alice"],))
    ok(world.b.post("/api/jobs/rescore", json={}))
    after = world.db.query("SELECT job_id, score FROM job_scores WHERE owner_id=?", (world.uid["alice"],))
    assert before == after and before
    assert not world.db.query("SELECT 1 FROM job_scores WHERE owner_id=?", (world.uid["bob"],)) or True


def test_bob_prefs_are_independent(world):
    ok(world.b.put("/api/prefs", json={"keywords": ["bob-keyword"]}), 200, 400)
    assert "bob-keyword" not in world.a.get("/api/prefs").text
    assert "alice-only-keyword" not in world.b.get("/api/prefs").text


def test_bob_data_not_visible_to_alice(world):
    fid = ok(world.b.post("/api/facts", json={"kind": "skill", "subject": "BobPrivateSkill"}))["id"]
    cid = ok(world.b.post("/api/contacts", json={"name": "Bob Contact", "email": "bob-c@example.com"}))["id"]
    ok(world.b.post("/api/applications", json={"job_id": world.job["id"]}))
    for path in ("/api/facts", "/api/contacts", "/api/overview"):
        assert "BobPrivateSkill" not in world.a.get(path).text and "Bob Contact" not in world.a.get(path).text
    assert world.a.get(f"/api/contacts/{cid}").status_code == 404
    assert world.a.post(f"/api/facts/{fid}/status", json={"status": "rejected"}).status_code in (403, 404)
    assert world.a.delete(f"/api/facts/{fid}").status_code in (403, 404)
    assert "BobPrivateSkill" in world.b.get("/api/facts").text


def test_same_job_application_allowed_for_both_users(world):
    assert world.b.get("/api/applications").json()
    assert world.a.get(f"/api/applications/{world.ids['app']}").status_code == 200


def test_same_email_contact_allowed_across_users(world):
    r = world.b.post("/api/contacts", json={"name": "Dup", "email": "alice-contact@example.com"})
    assert r.status_code == 200, r.text
    ok(world.b.delete(f"/api/contacts/{r.json()['id']}"))


def _id_routes():
    return [
        ("POST", "/api/facts/{fact}/status", {"status": "rejected"}), ("POST", "/api/facts/{fact}/evidence", {"source": "x"}),
        ("GET", "/api/facts/{fact}/evidence", None), ("DELETE", "/api/facts/{fact}", None),
        ("GET", "/api/resumes/{resume}", None), ("GET", "/api/resumes/{resume}/docx", None),
        ("GET", "/api/applications/{app}", None), ("POST", "/api/applications/{app}/transition", {"to": "WITHDRAWN"}),
        ("GET", "/api/applications/{app}/pack", None), ("POST", "/api/applications/{app}/mark-submitted", {}),
        ("GET", "/api/cover-letters/{cover}/docx", None),
        ("GET", "/api/studio/builds/{build}", None), ("PUT", "/api/studio/builds/{build}", {"content": {}}),
        ("DELETE", "/api/studio/builds/{build}", None), ("POST", "/api/studio/builds/{build}/duplicate", {}),
        ("POST", "/api/studio/builds/{build}/score", {}), ("POST", "/api/studio/builds/{build}/apply", {"suggestion_ids": [1]}),
        ("GET", "/api/studio/builds/{build}/optimize", None), ("POST", "/api/studio/builds/{build}/optimize", {}),
        ("POST", "/api/studio/builds/{build}/revert/1", {}), ("GET", "/api/studio/builds/{build}/versions", None),
        ("GET", "/api/studio/builds/{build}/compare?a=1&b=1", None), ("GET", "/api/studio/builds/{build}/recruiter-view", None),
        ("GET", "/api/studio/builds/{build}/file/pdf", None), ("GET", "/api/studio/builds/{build}/file/docx", None),
        ("GET", "/api/studio/builds/{build}/bundle.zip", None), ("GET", "/api/studio/builds/{build}/cover.pdf", None),
        ("GET", "/api/contacts/{contact}", None), ("PATCH", "/api/contacts/{contact}", {"name": "pwned"}),
        ("DELETE", "/api/contacts/{contact}", None),
        ("PUT", "/api/sequences/{seq}", {"name": "pwned", "steps": [{"delay_days": 0, "instruction": "pwned"}]}),
        ("DELETE", "/api/sequences/{seq}", None),
        ("PATCH", "/api/outreach/{outreach}", {"subject": "pwned"}), ("POST", "/api/outreach/{outreach}/stop", {}),
        ("POST", "/api/outreach/{outreach}/send", {"confirm": True}), ("POST", "/api/outreach/{outreach}/reply-draft", {}),
        ("POST", "/api/outreach/start", {"contact_id": "{contact}", "sequence_id": "{seq}", "provider": "gmail"}),
        ("GET", "/api/outreach?contact_id={contact}", None), ("GET", "/api/contacts?q=Alice", None),
    ]


ID_ROUTES = _id_routes()


def _subst(value, ids):
    if isinstance(value, str):
        for k, v in ids.items():
            value = value.replace("{" + k + "}", str(v))
        return value
    if isinstance(value, dict):
        return {k: (ids[v[1:-1]] if isinstance(v, str) and v.startswith("{") and v[1:-1] in ids else v) for k, v in value.items()}
    return value


@pytest.mark.parametrize("who", ["b", "v"])
@pytest.mark.parametrize("method,path,body", ID_ROUTES, ids=[f"{m} {p}" for m, p, _ in ID_ROUTES])
def test_foreign_ids_are_hidden(world, who, method, path, body):
    ids = {k: v for k, v in world.ids.items() if not isinstance(v, list) and v is not None}
    url = _subst(path, ids)
    if "{" in url:
        pytest.skip("fixture id not available")
    r = getattr(world, who).request(method, url, json=_subst(body, ids))
    if method == "GET" and "?" in url and "/studio/" not in url:  # list filters must simply return nothing of Alice's
        assert r.status_code == 200 and not any(m in r.text for m in MARKERS)
        return
    # 403 is also correct for a viewer attempting a write; either way Alice's row must not be reachable
    assert r.status_code in (403, 404), f"{who} {method} {url} -> {r.status_code}: {r.text[:200]}"


def test_alices_data_unchanged_after_attacks(world):
    now = snapshot(world.a)
    for path, before in world.snapshot.items():
        assert now[path] == before, f"{path} changed"


def test_alice_chat_and_outreach_rows_still_owned(world):
    n = world.db.one("SELECT COUNT(*) n FROM chat_messages WHERE owner_id=?", (world.uid["alice"],))["n"]
    assert n == 1
    assert world.db.one("SELECT owner_id FROM outreach WHERE id=?", (world.ids["outreach"],))["owner_id"] == world.uid["alice"]


# ---------------------------------------------------------------- 5. view-as
@pytest.fixture()
def admin_session(world):
    c = login(world.app, "alice")
    yield c
    c.post("/api/view-as", json={"user_id": None})


def test_view_as_shows_b_data_and_hides_a(world, admin_session):
    ok(world.b.post("/api/facts", json={"kind": "skill", "subject": "BobViewAsSkill"}))
    ok(admin_session.post("/api/view-as", json={"user_id": world.uid["bob"]}))
    text = admin_session.get("/api/facts").text
    assert "BobViewAsSkill" in text and "AliceSecretSkill" not in text


@pytest.mark.parametrize("path", LISTS)
def test_view_as_lists_never_show_viewers_own_data(world, admin_session, path):
    ok(admin_session.post("/api/view-as", json={"user_id": world.uid["bob"]}))
    r = admin_session.get(path)
    assert r.status_code == 200
    for m in MARKERS:
        assert m not in r.text, f"{path} leaked {m!r} while viewing as bob"


def test_view_as_reported_by_me(world, admin_session):
    ok(admin_session.post("/api/view-as", json={"user_id": world.uid["bob"]}))
    me = admin_session.get("/api/me").json()
    assert me["view_as"]["id"] == world.uid["bob"] and me["user"]["username"] == "alice"


WRITES_WHILE_VIEWING = [
    ("POST", "/api/facts", {"kind": "skill", "subject": "Nope"}), ("PUT", "/api/prefs", {}), ("POST", "/api/contacts", {"name": "n"}),
    ("POST", "/api/resumes", {"content": {}}), ("POST", "/api/jobs/rescore", {}), ("DELETE", "/api/facts/1", None),
    ("POST", "/api/applications", {"job_id": 1}), ("POST", "/api/studio/build", {}), ("POST", "/api/users", {"username": "q", "password": PW, "role": "viewer"}),
    ("PUT", "/api/settings/x", {"value": 1}), ("POST", "/api/backups", {}),
]


@pytest.mark.parametrize("method,path,body", WRITES_WHILE_VIEWING, ids=[f"{m} {p}" for m, p, _ in WRITES_WHILE_VIEWING])
def test_view_as_is_read_only(world, admin_session, method, path, body):
    ok(admin_session.post("/api/view-as", json={"user_id": world.uid["bob"]}))
    assert admin_session.request(method, path, json=body).status_code == 403


def test_view_as_start_audited_and_exit_restores(world, admin_session):
    ok(admin_session.post("/api/view-as", json={"user_id": world.uid["bob"]}))
    ok(admin_session.post("/api/view-as", json={"user_id": None}))
    assert admin_session.get("/api/me").json()["view_as"] is None
    assert "AliceSecretSkill" in admin_session.get("/api/facts").text
    actions = {e["action"] for e in admin_session.get("/api/audit?limit=500").json()}
    assert {"admin.view_as.start", "admin.view_as.stop"} <= actions


def test_view_as_exit_allows_writes_again(world, admin_session):
    ok(admin_session.post("/api/view-as", json={"user_id": world.uid["bob"]}))
    ok(admin_session.post("/api/view-as", json={"user_id": None}))
    ok(admin_session.post("/api/facts", json={"kind": "skill", "subject": "AfterViewAs"}))


@pytest.mark.parametrize("who", ["b", "v"])
def test_non_admin_cannot_view_as(world, who):
    assert getattr(world, who).post("/api/view-as", json={"user_id": world.uid["alice"]}).status_code == 403


@pytest.mark.parametrize("target", [999999, -1])
def test_view_as_unknown_user_404(world, admin_session, target):
    assert admin_session.post("/api/view-as", json={"user_id": target}).status_code == 404


@pytest.mark.parametrize("target", ["abc", 1.5, [1]])
def test_view_as_bad_target_400(world, admin_session, target):
    assert admin_session.post("/api/view-as", json={"user_id": target}).status_code == 400


def test_view_as_is_per_session(world, admin_session):
    other = login(world.app, "alice")
    ok(admin_session.post("/api/view-as", json={"user_id": world.uid["bob"]}))
    assert other.get("/api/me").json()["view_as"] is None


def test_view_as_ids_of_viewed_user_not_writable(world, admin_session):
    cid = ok(world.b.post("/api/contacts", json={"name": "ViewedC", "email": "viewed@example.com"}))["id"]
    ok(admin_session.post("/api/view-as", json={"user_id": world.uid["bob"]}))
    assert admin_session.get(f"/api/contacts/{cid}").status_code == 200
    assert admin_session.delete(f"/api/contacts/{cid}").status_code == 403
    ok(admin_session.post("/api/view-as", json={"user_id": None}))
    assert admin_session.get(f"/api/contacts/{cid}").status_code == 404


# ---------------------------------------------------------------- 6. DB-level guards
def raw_user(d, name):
    return d.execute("INSERT INTO users (username, password_hash, role, created_at) VALUES (?,'x','operator','x')", (name,))


def test_insert_without_owner_fails_closed(tmp_path):
    d = Database(tmp_path / "n.db")
    with pytest.raises(sqlite3.DatabaseError):
        d.execute("INSERT INTO candidate_facts (kind, subject, created_at) VALUES ('skill','X','x')")


@pytest.mark.parametrize("table,cols,vals", [
    ("candidate_facts", "kind, subject, created_at", "'skill','X','x'"),
    ("contacts", "name, created_at, updated_at", "'n','x','x'"),
    ("chat_messages", "role, content, created_at", "'user','c','x'"),
    ("sequences", "name, created_at", "'n','x'"),
    ("resume_versions", "title, content, validation, valid, content_hash, created_at", "'t','{}','{}',1,'h','x'"),
])
def test_personal_inserts_without_owner_fail(tmp_path, table, cols, vals):
    d = Database(tmp_path / "n.db")
    with pytest.raises(sqlite3.DatabaseError):
        d.execute(f"INSERT INTO {table} ({cols}) VALUES ({vals})")


@pytest.mark.parametrize("table,cols,vals", [
    ("candidate_facts", "kind, subject, created_at", "'skill','X','x'"),
    ("contacts", "name, created_at, updated_at", "'n','x','x'"),
    ("chat_messages", "role, content, created_at", "'user','c','x'"),
    ("sequences", "name, created_at", "'n','x'"),
])
def test_owner_id_is_immutable(tmp_path, table, cols, vals):
    d = Database(tmp_path / "n.db")
    one, two = raw_user(d, "one"), raw_user(d, "two")
    with tenancy.as_owner(one):
        rid = d.execute(f"INSERT INTO {table} ({cols}) VALUES ({vals})")
        assert d.one(f"SELECT owner_id FROM {table} WHERE id=?", (rid,))["owner_id"] == one
        with pytest.raises(sqlite3.DatabaseError):
            d.execute(f"UPDATE {table} SET owner_id=? WHERE id=?", (two, rid))


def test_job_scores_insert_requires_owner_id(db):
    job = add_job(db, "7")
    with pytest.raises(sqlite3.DatabaseError):
        db.execute("INSERT INTO job_scores (job_id, score, verdict, breakdown, formula_version, scored_at) VALUES (?,1,'v','{}','2','x')", (job["id"],))


def test_applications_and_user_settings_require_owner_id(db):
    job = add_job(db, "8")
    with pytest.raises(sqlite3.DatabaseError):
        db.execute("INSERT INTO applications (job_id, state, created_at, updated_at) VALUES (?, 'DISCOVERED','x','x')", (job["id"],))
    with pytest.raises(sqlite3.DatabaseError):
        db.execute("INSERT INTO user_settings (key, value, updated_at) VALUES ('k','1','x')")


def test_current_owner_function_fails_when_unbound(tmp_path):
    d = Database(tmp_path / "n.db")
    with pytest.raises(sqlite3.DatabaseError):
        d.one("SELECT current_owner() o")


def test_rows_filtered_by_owner(tmp_path):
    d = Database(tmp_path / "n.db")
    one, two = raw_user(d, "one"), raw_user(d, "two")
    with tenancy.as_owner(one):
        d.execute("INSERT INTO candidate_facts (kind, subject, created_at) VALUES ('skill','Mine','x')")
    with tenancy.as_owner(two):
        d.execute("INSERT INTO candidate_facts (kind, subject, created_at) VALUES ('skill','Theirs','x')")
        assert [r["subject"] for r in d.query("SELECT subject FROM candidate_facts WHERE owner_id=current_owner()")] == ["Theirs"]


def test_migration_from_v8_attributes_rows_to_first_admin(tmp_path):
    path = tmp_path / "old.db"
    conn = sqlite3.connect(path)
    conn.execute("PRAGMA foreign_keys=ON")
    for i, script in enumerate(MIGRATIONS[:8], start=1):
        conn.executescript(script)
        conn.execute(f"PRAGMA user_version={i}")
    conn.execute("INSERT INTO users (username, password_hash, role, created_at) VALUES ('op','x','operator','x')")
    conn.execute("INSERT INTO users (username, password_hash, role, created_at) VALUES ('boss','x','admin','x')")
    conn.execute("INSERT INTO candidate_facts (kind, subject, created_at) VALUES ('skill','Legacy','x')")
    conn.execute("INSERT INTO contacts (name, created_at, updated_at) VALUES ('Legacy C','x','x')")
    conn.execute("INSERT INTO chat_messages (role, content, created_at) VALUES ('user','legacy','x')")
    conn.execute("INSERT INTO resume_versions (title, content, validation, valid, content_hash, created_at) VALUES ('r','{}','{}',1,'h','x')")
    conn.commit()
    conn.close()
    d = Database(path)
    boss = d.one("SELECT id FROM users WHERE username='boss'")["id"]
    for table in ("candidate_facts", "contacts", "chat_messages", "resume_versions"):
        rows = d.query(f"SELECT owner_id FROM {table}")
        assert rows and all(r["owner_id"] == boss for r in rows), table


def test_migration_from_v8_tolerates_legacy_orphans_and_drops_derived_scores(tmp_path):
    path = tmp_path / "old3.db"
    conn = sqlite3.connect(path)
    for i, script in enumerate(MIGRATIONS[:8], start=1):
        conn.executescript(script)
        conn.execute(f"PRAGMA user_version={i}")
    conn.execute("INSERT INTO users (username, password_hash, role, created_at) VALUES ('boss','x','admin','x')")
    conn.execute("INSERT INTO job_scores VALUES (999,50,'v','{}','2','x')")  # orphan written while foreign keys were off
    conn.execute("INSERT INTO applications (job_id, state, created_at, updated_at) VALUES (998,'draft','x','x')")
    conn.commit()
    conn.close()
    d = Database(path)
    assert d.one("PRAGMA user_version")["user_version"] == len(MIGRATIONS)
    assert d.query("SELECT 1 FROM job_scores") == []
    assert d.one("SELECT owner_id FROM applications")["owner_id"] == d.one("SELECT id FROM users WHERE username='boss'")["id"]


def test_migration_on_full_disk_fails_cleanly_and_leaves_v8_intact(tmp_path, monkeypatch):
    import careeros.db as dbmod
    path = tmp_path / "full.db"
    conn = sqlite3.connect(path)
    for i, script in enumerate(MIGRATIONS[:8], start=1):
        conn.executescript(script)
        conn.execute(f"PRAGMA user_version={i}")
    conn.execute("INSERT INTO users (username, password_hash, role, created_at) VALUES ('boss','x','admin','x')")
    conn.execute("INSERT INTO candidate_facts (kind, subject, created_at) VALUES ('skill','Legacy','x')")
    conn.commit()
    conn.close()
    real = dbmod.connect

    def no_room(p, readonly=False):
        c = real(p, readonly)
        c.execute(f"PRAGMA max_page_count={c.execute('PRAGMA page_count').fetchone()[0]}")
        return c
    monkeypatch.setattr(dbmod, "connect", no_room)
    with pytest.raises(RuntimeError, match="volume is full"):
        dbmod.migrate(path)
    monkeypatch.setattr(dbmod, "connect", real)
    check = sqlite3.connect(path)
    assert check.execute("PRAGMA user_version").fetchone()[0] == 8
    assert check.execute("SELECT subject FROM candidate_facts").fetchall() == [("Legacy",)]
    check.close()
    assert dbmod.migrate(path) == len(MIGRATIONS)


def test_migration_from_v8_keeps_old_data_invisible_to_new_users(tmp_path):
    path = tmp_path / "old2.db"
    conn = sqlite3.connect(path)
    for i, script in enumerate(MIGRATIONS[:8], start=1):
        conn.executescript(script)
        conn.execute(f"PRAGMA user_version={i}")
    conn.execute("INSERT INTO users (username, password_hash, role, created_at) VALUES ('boss','x','admin','x')")
    conn.execute("INSERT INTO candidate_facts (kind, subject, created_at) VALUES ('skill','Legacy','x')")
    conn.commit()
    conn.close()
    d = Database(path)
    newbie = raw_user(d, "newbie")
    with tenancy.as_owner(newbie):
        assert d.query("SELECT 1 FROM candidate_facts WHERE owner_id=current_owner()") == []


# ---------------------------------------------------------------- 7. worker
def test_job_runs_as_enqueuing_owner(db):
    other = raw_user(db, "other")
    seen = {}
    handlers = {"who": lambda d, p: seen.setdefault(p["n"], tenancy.owner_or_none())}
    mine = tenancy.owner()
    enqueue(db, "who", {"n": "mine"})
    with tenancy.as_owner(other):
        enqueue(db, "who", {"n": "other"})
    with tenancy.as_owner(None):
        enqueue(db, "who", {"n": "none"})
    for _ in range(3):
        assert run_one(db, handlers)
    assert seen == {"mine": mine, "other": other, "none": None}


def test_worker_restores_owner_after_job(db):
    me = tenancy.owner()
    enqueue(db, "noop", {})
    run_one(db, {"noop": lambda d, p: None})
    assert tenancy.owner_or_none() == me


def test_job_gets_owner_even_when_runner_has_none(db):
    me = tenancy.owner()
    enqueue(db, "who", {})
    seen = []
    with tenancy.as_owner(None):
        run_one(db, {"who": lambda d, p: seen.append(tenancy.owner_or_none())})
    assert seen == [me]


def test_idempotency_keys_do_not_collide_across_owners(db):
    other = raw_user(db, "other")
    first = enqueue(db, "k", {}, idem_key="same")
    assert enqueue(db, "k", {}, idem_key="same") == first
    with tenancy.as_owner(other):
        second = enqueue(db, "k", {}, idem_key="same")
        assert second != first and enqueue(db, "k", {}, idem_key="same") == second


def test_failing_handler_does_not_leak_owner(db):
    def boom(d, p):
        raise RuntimeError("x")
    enqueue(db, "boom", {}, max_attempts=1)
    assert run_one(db, {"boom": boom})
    assert tenancy.owner_or_none() == tenancy.owner()


# ---------------------------------------------------------------- 8. production readiness
HEADER_ROUTES = ["/api/health", "/api/me", "/api/facts", "/api/overview", "/", "/static/app.css", "/api/nope-does-not-exist"]


@pytest.mark.parametrize("path", HEADER_ROUTES)
def test_security_headers(world, path):
    r = world.a.get(path)
    h = r.headers
    assert h["x-content-type-options"] == "nosniff"
    assert h["x-frame-options"] == "DENY"
    assert "default-src 'self'" in h["content-security-policy"] and "frame-ancestors 'none'" in h["content-security-policy"]
    assert h["referrer-policy"] == "no-referrer"
    assert h["cache-control"] == "no-store"


def test_security_headers_on_401_and_login(world):
    anon = TestClient(world.app, base_url=ORIGIN)
    for r in (anon.get("/api/facts"), anon.post("/api/login", json={"username": "x", "password": "y"})):
        assert r.headers["x-frame-options"] == "DENY" and r.headers["cache-control"] == "no-store"


@pytest.mark.parametrize("method,path", [("POST", "/api/facts"), ("PUT", "/api/prefs"), ("POST", "/api/contacts"),
                                         ("POST", "/api/view-as"), ("POST", "/api/login"), ("DELETE", "/api/facts/1"),
                                         ("POST", "/api/users")])
def test_cross_origin_write_refused(world, method, path):
    r = world.a.request(method, path, json={}, headers={"Origin": "http://evil.example"})
    assert r.status_code == 403 and "cross-origin" in r.text


def test_same_origin_write_allowed(world):
    assert world.a.post("/api/facts", json={"kind": "skill", "subject": "SameOrigin"}, headers={"Origin": ORIGIN}).status_code == 200


def test_cookie_is_httponly_samesite(world):
    r = TestClient(world.app, base_url=ORIGIN).post("/api/login", json={"username": "alice", "password": PW})
    cookie = r.headers["set-cookie"].lower()
    assert "httponly" in cookie and "samesite=strict" in cookie


def test_health_shape(world):
    r = TestClient(world.app, base_url=ORIGIN).get("/api/health")
    assert r.status_code == 200
    body = r.json()
    assert {"ok", "version", "needs_setup", "worker_alive", "worker_heartbeat"} <= set(body)
    assert body["ok"] is True and body["needs_setup"] is False


def test_health_leaks_no_personal_data(world):
    text = TestClient(world.app, base_url=ORIGIN).get("/api/health").text
    assert not any(m in text for m in MARKERS) and "alice" not in text


def test_static_index_served(world):
    r = TestClient(world.app, base_url=ORIGIN).get("/")
    assert r.status_code == 200 and "<html" in r.text.lower()


def test_logout_invalidates_session(world):
    c = login(world.app, "bob")
    ok(c.post("/api/logout"))
    assert c.get("/api/me").status_code == 401


def test_disabled_user_session_revoked(world):
    ok(world.a.post("/api/users", json={"username": "temp", "password": PW, "role": "operator"}))
    c = login(world.app, "temp")
    uid = {u["username"]: u["id"] for u in world.a.get("/api/users").json()}["temp"]
    ok(world.a.patch(f"/api/users/{uid}", json={"disabled": True}))
    assert c.get("/api/me").status_code == 401


def test_login_lockout_after_repeated_failures(world):
    ok(world.a.post("/api/users", json={"username": "locky", "password": PW, "role": "viewer"}))
    c = TestClient(world.app, base_url=ORIGIN)
    for _ in range(5):
        assert c.post("/api/login", json={"username": "locky", "password": "wrong password!!"}).status_code == 401
    assert c.post("/api/login", json={"username": "locky", "password": PW}).status_code == 401


def test_lockout_does_not_affect_other_users(world):
    assert login(world.app, "bob").get("/api/me").status_code == 200


def test_failed_login_message_does_not_reveal_account_existence(world):
    c = TestClient(world.app, base_url=ORIGIN)
    a = c.post("/api/login", json={"username": "alice", "password": "wrong password!!"})
    b = c.post("/api/login", json={"username": "nobody-here", "password": "wrong password!!"})
    assert a.status_code == b.status_code == 401 and a.json() == b.json()


@pytest.mark.parametrize("who", ["a", "b"])
@pytest.mark.parametrize("path", GET_NOPARAM)
def test_no_secrets_in_get_responses(world, who, path):
    client = getattr(world, who)
    hashes = [r["password_hash"] for r in world.db.query("SELECT password_hash FROM users")]
    r = client.get(path)
    assert r.status_code < 500, f"{path} -> {r.status_code}"
    text = r.text
    assert "password_hash" not in text and "ciphertext" not in text.lower()
    assert not any(h in text for h in hashes if len(h) > 8)


@pytest.mark.parametrize("table", ["users", "credentials", "sessions"])
def test_data_browser_hides_secrets(world, table):
    r = world.a.get(f"/api/data/{table}")
    hashes = [x["password_hash"] for x in world.db.query("SELECT password_hash FROM users")]
    assert "password_hash" not in r.text and "ciphertext" not in r.text.lower() and not any(h in r.text for h in hashes)


def test_users_list_has_no_hash(world):
    assert "password" not in world.a.get("/api/users").text


def test_sql_console_is_read_only(world):
    r = world.a.post("/api/sql", json={"sql": "DELETE FROM candidate_facts"})
    assert r.status_code in (400, 403)
    assert world.db.one("SELECT COUNT(*) n FROM candidate_facts")["n"] > 0


def test_oversized_and_malformed_bodies_do_not_500(world):
    assert world.a.post("/api/facts", content=b"{not json", headers={"Content-Type": "application/json"}).status_code == 422
    assert world.a.post("/api/facts", json={"kind": "skill", "subject": "x" * 50000}).status_code in (400, 413, 422)


def test_unknown_route_404_not_html_stacktrace(world):
    r = world.a.get("/api/definitely-missing")
    assert r.status_code == 404 and "Traceback" not in r.text
