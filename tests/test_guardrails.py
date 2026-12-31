"""Cloud runtime detection, cost guardrails, location gates, shared search and outreach suppression."""
from datetime import datetime, timezone

import pytest

from careeros import autopilot, copilot, outreach, runtime
from careeros.discovery.ingest import archive_stale, record_failure
from careeros.jobsearch import tokens
from careeros.matching import score_job
from careeros.sync import _due
from careeros.worker import WorkerPool

from test_core import add_job, client, db  # noqa: F401

RAILWAY_VARS = ("RAILWAY_ENVIRONMENT", "RAILWAY_ENVIRONMENT_NAME", "RAILWAY_PUBLIC_DOMAIN", "RAILWAY_PROJECT_ID",
                "CAREEROS_ENV", "CAREEROS_PUBLIC_URL", "CAREEROS_MAIL_REDIRECT_BASE", "CAREEROS_SECURE_COOKIES",
                "CAREEROS_LOW_RESOURCE_MODE", "CAREEROS_WORKERS")


@pytest.fixture()
def env(monkeypatch):
    for name in RAILWAY_VARS:
        monkeypatch.delenv(name, raising=False)
    return monkeypatch


def test_local_defaults(env):
    d = runtime.detect()
    assert d.label == "Local" and not d.cloud and not d.low_resource
    assert runtime.worker_count() == 3 and runtime.secure_cookies() is False
    assert runtime.redirect_base(8765) == ("http://127.0.0.1:8765", "default")


def test_railway_is_cloud_low_resource_with_https_redirect(env):
    env.setenv("RAILWAY_ENVIRONMENT", "production")
    env.setenv("RAILWAY_PUBLIC_DOMAIN", "careeros-x.up.railway.app")
    d = runtime.detect()
    assert d.cloud and d.label == "Cloud · Production" and d.low_resource
    assert runtime.worker_count() == 1 and runtime.secure_cookies() is True
    assert runtime.redirect_base(8765)[0] == "https://careeros-x.up.railway.app"
    env.setenv("CAREEROS_MAIL_REDIRECT_BASE", "https://jobs.example.com")
    assert runtime.redirect_base(8765) == ("https://jobs.example.com", "CAREEROS_MAIL_REDIRECT_BASE")
    env.setenv("CAREEROS_WORKERS", "2")
    assert runtime.worker_count() == 2


def test_redirect_diagnostics_names_the_env_var(env):
    ok = runtime.redirect_diagnostics("http://127.0.0.1:8765", 8765, "127.0.0.1:8765")
    assert ok["host_match"] and ok["fix"] is None
    local = runtime.redirect_diagnostics("http://127.0.0.1:8765", 8765, "localhost:8765")
    assert not local["host_match"] and "127.0.0.1:8765" in local["fix"]
    env.setenv("RAILWAY_PUBLIC_DOMAIN", "careeros-x.up.railway.app")
    cloud = runtime.redirect_diagnostics("https://careeros-x.up.railway.app", 8765, "careeros-x.up.railway.app")
    assert cloud["host_match"] and cloud["fix"] is None
    wrong = runtime.redirect_diagnostics("https://old.up.railway.app", 8765, "careeros-x.up.railway.app")
    assert "CAREEROS_MAIL_REDIRECT_BASE=https://careeros-x.up.railway.app" in wrong["fix"]


def test_pause_reason_is_reported_and_dead_pool_is_offline(db):
    pool = WorkerPool(db, {}, size=1)
    pool.pause("user paused", "owner")
    assert pool.pause_info["reason"] == "user paused" and pool.paused
    pool.resume()
    assert not pool.paused and not pool.is_alive()  # never started: not "online"


def test_failing_source_backs_off_then_opens_circuit(db):
    sid = db.execute("INSERT INTO job_sources (provider, tenant, enabled, created_at) VALUES ('lever','gone',1,'x')")
    first = record_failure(db, sid, "404")
    assert first["fail_count"] == 1 and not first["circuit_open"]
    assert not _due(db.one("SELECT * FROM job_sources WHERE id=?", (sid,)), 3600, datetime.now(timezone.utc))
    for _ in range(4):
        last = record_failure(db, sid, "404")
    assert last["circuit_open"] and last["fail_count"] == 5


def test_cross_source_duplicates_are_skipped_and_stale_jobs_archived(db):
    add_job(db, "a1", company="Acme Inc.", title="Data Engineer", location="Pune")
    db.execute("INSERT INTO job_sources (provider, tenant, created_at) VALUES ('lever','acme','x')")
    from careeros.discovery.ingest import upsert_jobs
    other = db.one("SELECT * FROM job_sources WHERE provider='lever'")
    twin = dict(provider="lever", tenant="acme", external_id="z9", title="Data Engineer", company="ACME", location="Pune",
                remote=False, employment_type=None, department=None, salary_min=None, salary_max=None, salary_currency=None,
                url="u2", apply_url="a2", description="", posted_at=None, source_updated_at=None, content_hash="z",
                injection_flags=[])
    stats = upsert_jobs(db, other, [twin], complete=False)
    assert stats["duplicates"] == 1 and stats["new"] == 0
    db.execute("UPDATE jobs SET last_seen_at='2000-01-01T00:00:00.000000Z'")
    assert archive_stale(db, 30) == 1
    assert db.one("SELECT COUNT(*) n FROM jobs")["n"] == 1  # archived, never deleted


@pytest.mark.parametrize("location, remote, ok", [
    ("Sunnyvale, CA", False, False), ("Makati, Philippines", False, False), ("Bellevue, WA", False, False),
    ("Remote - US only", True, False), ("Bengaluru, India", False, True), ("Remote (APAC)", True, True),
])
def test_location_is_a_hard_gate(location, remote, ok):
    prefs = {"locations": ["India"], "remote_ok": True, "target_titles": ["Python Engineer"]}
    out = score_job({"title": "Python Engineer", "description": "Python", "location": location, "remote": remote},
                    {"python": "role"}, prefs)
    assert (out["verdict"] != "excluded") is ok
    if not ok:
        assert out["score"] < 100 and out["summary"]["hard_fail"]


@pytest.mark.parametrize("location, remote, ok", [("Pune, India", False, False), ("Remote", True, True)])
def test_remote_only_preference_excludes_on_site_roles(location, remote, ok):
    prefs = {"locations": ["Remote"], "target_titles": ["Python Engineer"]}
    out = score_job({"title": "Python Engineer", "description": "Python", "location": location, "remote": remote}, {"python": "role"}, prefs)
    assert (out["verdict"] != "excluded") is ok


def test_summary_lists_missing_skills_and_work_authorization_gate():
    job = {"title": "Python Engineer", "description": "Python, Kubernetes and Terraform. Must be a US citizen.",
           "location": "Remote", "remote": True}
    out = score_job(job, {"python": "role"}, {"work_authorization": ["India"]})
    assert out["verdict"] == "excluded"
    assert "kubernetes" in [s.lower() for s in out["summary"]["missing_skills"]]
    assert {"skills", "experience", "location", "salary", "freshness"} <= set(out["summary"])


def test_copilot_search_matches_the_jobs_page(db):
    add_job(db, "p1", title="Senior Backend Engineer", description="We use Python and Django", remote=True)
    assert tokens("remote Python jobs") == (["python"], True)
    assert copilot.search_jobs(db, {"q": "remote Python jobs"})["total"] == 1
    assert copilot.search_jobs(db, {"q": "remote Golang jobs"})["total"] == 0


def test_company_cap_prepares_one_per_company(db, monkeypatch):
    jobs = [add_job(db, e, company=c, title=f"Engineer {e}") for e, c in
            (("1", "Acme"), ("2", "Acme Inc"), ("3", "Beta"), ("4", "Beta"))]
    for j in jobs:
        db.execute("INSERT INTO job_scores (owner_id, job_id, score, verdict, breakdown, formula_version, scored_at) "
                   "VALUES (current_owner(),?,90,'strong','{}','3','x')", (j["id"],))
    db.execute("INSERT INTO applications (owner_id, job_id, state, created_at, updated_at) VALUES (current_owner(),?,?,'x','x')",
               (jobs[0]["id"], "AWAITING_APPROVAL"))
    monkeypatch.setattr("careeros.ai.enrich_candidates", lambda db, n: {})
    monkeypatch.setattr(autopilot, "prepare", lambda db, jid: {"valid": True})
    out = autopilot.prepare_matches(db, {**autopilot.DEFAULT_CFG})
    assert len(out["prepared"]) == 1 and out["prepared"][0] in (jobs[2]["id"], jobs[3]["id"])
    assert out["skipped_company_cap"] == 2


def test_suppression_blocks_send(db):
    assert outreach.set_suppression(db, "@Spam.com, jane@x.io", "owner") == ["spam.com", "jane@x.io"]
    assert outreach.suppressed(db, "bob@mail.spam.com") == "spam.com"
    assert outreach.suppressed(db, "jane@x.io") == "jane@x.io" and outreach.suppressed(db, "joe@x.io") is None
    with pytest.raises(ValueError):
        outreach.set_suppression(db, ["not an email"], "owner")


def test_suppression_api_and_health_deployment(client):
    r = client.put("/api/outreach/suppression", json={"entries": ["blocked.com"]})
    assert r.status_code == 200 and r.json()["entries"] == ["blocked.com"]
    assert client.get("/api/outreach/suppression").json()["entries"] == ["blocked.com"]
    assert client.get("/health").json()["deployment"]["label"] == "Local"
    jobs = client.get("/api/jobs?limit=1000").json()
    assert jobs["limit"] == 200


# ---- personalisation ----
def test_ui_prefs_roundtrip_are_per_user_and_validated(client):
    assert client.get("/api/me/ui-prefs").json() == {"prefs": None, "updated_at": None}
    body = {"theme": "dark", "workspaceName": "Job search 2027", "navHidden": ["sql", "audit"], "homeHidden": ["skills"],
            "jobsPageSize": 50, "jobViews": {"v1": {"name": "India remote", "f": {"remote": True, "sort": "score"}}}}
    assert client.put("/api/me/ui-prefs", json=body).status_code == 200
    assert client.get("/api/me/ui-prefs").json()["prefs"] == body
    assert client.put("/api/me/ui-prefs", json={"apiKey": "x"}).status_code == 400
    assert client.put("/api/me/ui-prefs", json={"navHidden": ["x" * 41]}).status_code == 400
    assert client.put("/api/me/ui-prefs", json={"displayName": "y" * 20000}).status_code == 400
    assert client.put("/api/me/ui-prefs", json={"jobViews": {f"v{i}": {"name": "n", "f": {}} for i in range(13)}}).status_code == 400

    client.post("/api/users", json={"username": "viewer1", "password": "another long passphrase", "role": "viewer"})
    client.post("/api/logout")
    login = client.post("/api/login", json={"username": "viewer1", "password": "another long passphrase"})
    client.headers["X-CSRF-Token"] = login.json()["csrf"]
    assert client.get("/api/me/ui-prefs").json()["prefs"] is None  # another user's layout never leaks
    assert client.put("/api/me/ui-prefs", json={"theme": "light"}).status_code == 200  # read-only roles may still personalise


def test_match_weights_are_validated_and_change_scores(client):
    assert client.put("/api/prefs", json={"weights": {"skills": -1}}).status_code == 400
    assert client.put("/api/prefs", json={"weights": {"vibes": 10}}).status_code == 400
    assert client.put("/api/prefs", json={"weights": {k: 0 for k in ("skills", "title", "location", "salary", "experience", "freshness", "timezone")}}).status_code == 400
    assert client.put("/api/prefs", json={"weights": {"location": 90}}).status_code == 200
    w = client.get("/api/prefs").json()["weights"]
    assert w["location"] == 90 and w["skills"] == 55  # unspecified components keep defaults

    job = {"title": "Python Engineer", "company": "Acme", "location": "Remote", "remote": True, "description": "Python and SQL"}
    prefs = {"target_titles": ["Python Engineer"], "remote_ok": True}
    skills_heavy = score_job(job, {"java": "expert"}, {**prefs, "weights": {"skills": 100, "title": 1, "location": 1}})
    title_heavy = score_job(job, {"java": "expert"}, {**prefs, "weights": {"skills": 1, "title": 100, "location": 1}})
    assert title_heavy["score"] > skills_heavy["score"]
