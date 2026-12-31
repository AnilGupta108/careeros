import json

import pytest
from fastapi.testclient import TestClient

from careeros import enrich, research
from careeros import tenancy
from careeros.api.app import create_app
from careeros.config import Config
from careeros.db import Database
from careeros.security import Vault

PW = "correct horse battery"
MX_OK = lambda d: ["mx." + d]  # noqa: E731


@pytest.fixture()
def db(tmp_path):
    d = Database(tmp_path / "t.db")
    uid = d.execute("INSERT INTO users (username, password_hash, role, created_at) VALUES ('owner','x','admin','x')")
    with tenancy.as_owner(uid):
        yield d


@pytest.fixture()
def vault(db, tmp_path):
    return Vault(db, tmp_path / "k.key")


@pytest.fixture()
def client(tmp_path):
    cfg = Config(home=tmp_path, host="127.0.0.1", port=0)
    with TestClient(create_app(cfg, start_worker=False), base_url="http://testserver") as c:
        c.post("/api/setup", json={"username": "admin", "password": PW})
        r = c.post("/api/login", json={"username": "admin", "password": PW})
        c.headers["X-CSRF-Token"] = r.json()["csrf"]
        with tenancy.as_owner(r.json()["user"]["id"]):
            yield c


def add_contact(db, name="Jane Doe", domain="acme.test", email="", status="none"):
    return db.execute("INSERT INTO contacts (name, company, company_domain, email, email_status, created_at, updated_at) "
                      "VALUES (?,?,?,?,?,?,?)", (name, "Acme", domain, email, status, "t", "t"))


def test_verify_email_flags_and_statuses():
    assert enrich.verify_email("not-an-email", MX_OK)["status"] == "invalid"
    assert enrich.verify_email("jane@acme.test", lambda d: [])["status"] == "invalid"
    assert enrich.verify_email("jane@acme.test", lambda d: None)["status"] == "none"
    assert enrich.verify_email("jane@acme.test", MX_OK)["status"] == "mx_ok"
    assert enrich.verify_email("jane@acme.test", MX_OK, guessed=True)["status"] == "pattern"
    assert enrich.verify_email("jane@acme.test", MX_OK, confirmed=True)["status"] == "confirmed"
    info = enrich.verify_email("info@mailinator.com", MX_OK)
    assert info["role"] and info["disposable"] and info["status"] == "invalid"


def test_pattern_candidates():
    assert enrich.pattern_candidates("José Álvarez", "x.com")[:3] == ["jose.alvarez@x.com", "josealvarez@x.com", "jalvarez@x.com"]


def test_waterfall_page_hit_is_confirmed_and_recorded(db, vault):
    cid = add_contact(db)
    pages = {"https://acme.test/": "<title>Acme</title>", "https://acme.test/contact":
             '<a href="mailto:jane.doe@acme.test">Jane</a> info@acme.test other@evil.test'}

    def fetch(url):
        if url not in pages:
            raise ValueError("404")
        return pages[url]
    out = enrich.waterfall_contact(db, vault, cid, "admin", resolver=MX_OK, fetch=fetch)
    assert (out["email"], out["status"], out["source"]) == ("jane.doe@acme.test", "confirmed", "public_page")
    assert [s["provider"] for s in out["steps"] if s["outcome"] != "skipped"] == ["local", "public_pages"]
    row = db.one("SELECT email, email_status, email_source FROM contacts WHERE id=?", (cid,))
    assert row == {"email": "jane.doe@acme.test", "email_status": "confirmed", "email_source": "public_page"}
    run = db.one("SELECT steps FROM enrichment_runs WHERE contact_id=?", (cid,))
    assert all(s["cost"] == 0 for s in json.loads(run["steps"]))
    audit = db.one("SELECT detail FROM audit_events WHERE action='contact.enrich'")
    assert "jane" not in audit["detail"]


def test_waterfall_pattern_is_never_confirmed_and_apollo_skipped_without_key(db, vault):
    cid = add_contact(db)
    out = enrich.waterfall_contact(db, vault, cid, fetch=lambda u: "<p>nothing</p>", resolver=MX_OK)
    assert out["status"] == "pattern" and out["email"] == "jane.doe@acme.test"
    assert {"provider": "apollo", "outcome": "skipped"}.items() <= next(s for s in out["steps"] if s["provider"] == "apollo").items()
    assert db.one("SELECT email_status FROM contacts WHERE id=?", (cid,))["email_status"] == "pattern"


def test_waterfall_local_then_apollo(db, vault):
    add_contact(db, email="jane@acme.test", status="confirmed")
    cid = add_contact(db, name="Jane Doe", domain="acme.test")
    out = enrich.waterfall_contact(db, vault, cid, fetch=lambda u: "", resolver=MX_OK)
    assert out["source"] == "local:contact"

    vault.put(enrich.APOLLO_VAULT_NAME, "apollo", "k", "t")
    seen = {}

    def apollo(params, key):
        seen.update(params, key=key)
        return {"person": {"email": "bob.r@acme.test", "email_status": "verified", "organization": {"name": "Acme"}}}
    out = enrich.find_email(db, vault, "Bob Ray", "acme.test", fetch=lambda u: "", resolver=MX_OK, apollo=apollo)
    assert (out["email"], out["source"], out["status"]) == ("bob.r@acme.test", "apollo", "mx_ok")
    assert seen == {"name": "Bob Ray", "domain": "acme.test", "key": "k"}


def test_research_drops_unverified_quotes(db, vault):
    html = "<html><body><h1>Acme</h1><p>Our Head of Data Engineering is Sam Lee and we are hiring.</p></body></html>"
    data = {"answer": "Sam Lee", "findings": [
        {"claim": "Sam leads data eng", "source_url": "https://acme.test/about", "quote": "Head of Data Engineering is Sam Lee"},
        {"claim": "Raised $50M", "source_url": "https://acme.test/about", "quote": "raised fifty million dollars"},
        {"claim": "x", "source_url": "https://other.test/", "quote": "Head of Data Engineering is Sam Lee"}]}
    out = research.run_research(db, vault, "acme.test", "who leads data engineering?", max_pages=2,
                                fetch=lambda u: html, llm=lambda *a: (data, {"model": "m"}))
    r = out["result"]
    assert [f["claim"] for f in r["findings"]] == ["Sam leads data eng"] and r["dropped"] == 2
    assert out["model"] == "m" and db.one("SELECT COUNT(*) n FROM research_runs")["n"] == 1

    out = research.run_research(db, vault, "acme.test", "q?", max_pages=1, fetch=lambda u: html,
                                llm=lambda *a: ({"answer": "Sam", "findings": []}, {"model": "m"}))
    assert out["result"]["answer"] == research.NOT_FOUND


def test_research_blocks_private_urls(db, vault):
    out = research.run_research(db, vault, "Acme", "q", urls=["http://127.0.0.1/admin"],
                                llm=lambda *a: ({}, {}))
    assert out["status"] == "failed" and "not allowed" in out["sources"][0]["error"]


def test_routes(client, monkeypatch):
    monkeypatch.setattr(enrich, "resolve_mx", MX_OK)
    assert client.post("/api/enrich/email-check", json={"email": "a@acme.test"}).json()["status"] == "mx_ok"
    assert client.get("/api/admin/apollo").json() == {"configured": False}
    assert client.put("/api/admin/apollo", json={"api_key": "abc"}).json() == {"configured": True}
    assert client.get("/api/admin/apollo").json() == {"configured": True}
    assert client.post("/api/enrich/waterfall", json={"contact_id": 999}).status_code == 404
    assert client.post("/api/research", json={"subject": "", "question": "q"}).status_code == 400
    assert client.get("/api/research").json() == {"runs": []}
    assert client.get("/api/research/5").status_code == 404
