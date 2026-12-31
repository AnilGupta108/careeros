import json

import httpx
import pytest

from careeros.discovery.adapters import detect_provider
from careeros.discovery.careers import CareerPageError, find_ats_sources

from test_core import client  # noqa: F401


def test_greenhouse_embed_url_resolves_real_tenant():
    assert detect_provider("https://boards.greenhouse.io/embed/job_board?for=acme&b=x") == ("greenhouse", "acme")
    assert detect_provider("https://boards.greenhouse.io/embed/job_board/js?for=beta") == ("greenhouse", "beta")


def _page(html, url="https://example.com/careers"):
    def handler(request):
        return httpx.Response(200, text=html, headers={"content-type": "text/html"})
    return httpx.Client(transport=httpx.MockTransport(handler))


def test_finds_ats_links_and_embeds_in_careers_page(monkeypatch):
    monkeypatch.setattr("careeros.discovery.careers._public_host", lambda host: True)
    html = """<a href="https://jobs.lever.co/acme/123">Role</a>
    <script src="https://boards.greenhouse.io/embed/job_board/js?for=acme"></script>
    <a href="https://jobs.lever.co/acme">All roles</a><a href="https://jobs.ashbyhq.com/beta">Beta</a>"""
    found = find_ats_sources("https://example.com/careers", client=_page(html))
    assert [(f["provider"], f["tenant"]) for f in found] == [("lever", "acme"), ("greenhouse", "acme"), ("ashby", "beta")]
    assert all(f["evidence"].startswith("https://") for f in found)


def test_direct_ats_url_needs_no_fetch():
    assert find_ats_sources("https://jobs.lever.co/acme")[0]["tenant"] == "acme"


def test_js_rendered_careers_page_falls_back_to_official_ats_apis(monkeypatch):
    from careeros.discovery import careers
    from careeros.discovery.adapters import FetchError
    monkeypatch.setattr(careers, "_public_host", lambda host: True)
    probed = []

    def fake_fetch_json(url, client=None, etag=None):
        probed.append(url)
        if "boards-api.greenhouse.io/v1/boards/airbnb/" in url:
            return {"jobs": [{"id": 1, "title": "SWE", "absolute_url": "https://careers.airbnb.com/positions/1"}]}, None, False
        if "boards-api.greenhouse.io/v1/boards/gitlab/" in url:
            return {"jobs": [{"id": 2, "title": "SRE", "absolute_url": "https://job-boards.greenhouse.io/gitlab/jobs/2"}]}, None, False
        if "api.lever.co/v0/postings/gitlab" in url:
            return [], None, False  # board exists but is empty: not a match
        raise FetchError("HTTP 404")

    monkeypatch.setattr(careers, "fetch_json", fake_fetch_json)
    js_page = _page("<div id='app'></div><script src='/bundle.js'></script>")
    airbnb = find_ats_sources("https://careers.airbnb.com/", client=js_page)
    assert [(f["provider"], f["tenant"], f["confirmed"]) for f in airbnb] == [("greenhouse", "airbnb", True)]
    gitlab = find_ats_sources("https://about.gitlab.com/jobs/", client=_page("<p>Jobs load here</p>", "https://about.gitlab.com/jobs/"))
    assert [(f["provider"], f["tenant"], f["confirmed"]) for f in gitlab] == [("greenhouse", "gitlab", False)]
    assert {p.split("/")[2] for p in probed} == {"boards-api.greenhouse.io", "api.lever.co", "api.ashbyhq.com"}
    assert careers.company_slug("https://jobs.example.co.uk/careers") == "example"


def test_page_links_take_priority_over_name_probing(monkeypatch):
    from careeros.discovery import careers
    monkeypatch.setattr(careers, "_public_host", lambda host: True)
    monkeypatch.setattr(careers, "fetch_json", lambda *a, **k: (_ for _ in ()).throw(AssertionError("should not probe")))
    found = find_ats_sources("https://example.com/careers", client=_page('<a href="https://jobs.lever.co/acme">Jobs</a>'))
    assert found[0]["confirmed"] is True


@pytest.mark.parametrize("url", ["http://127.0.0.1/careers", "http://10.0.0.5/jobs", "http://169.254.169.254/latest",
                                 "http://[::1]/x", "file:///C:/Windows/win.ini", "https://example.com:8443/careers",
                                 "https://user:pw@example.com/careers"])
def test_refuses_private_or_unsafe_urls(url):
    with pytest.raises(CareerPageError):
        find_ats_sources(url)


def test_refuses_redirect_to_private_address(monkeypatch):
    monkeypatch.setattr("careeros.discovery.careers._public_host", lambda host: host == "example.com")
    client = httpx.Client(transport=httpx.MockTransport(
        lambda r: httpx.Response(302, headers={"location": "http://internal.local/admin"})))
    with pytest.raises(CareerPageError, match="not allowed"):
        find_ats_sources("https://example.com/careers", client=client)


def test_bulk_import_queues_careers_pages_and_worker_adds_sources(client, monkeypatch):
    from careeros.api.app import make_handlers
    from careeros.worker import run_one
    text = "https://jobs.lever.co/direct\nhttps://example.com/careers\nnot a url"
    r = client.post("/api/sources/bulk", json={"text": text}).json()
    assert r["added"] == 1 and r["queued"] == 1 and r["rejected"] == ["not a url"]
    assert client.post("/api/sources/bulk", json={"text": "https://example.com/careers"}).json()["queued"] == 0  # idempotent

    monkeypatch.setattr("careeros.discovery.careers.find_ats_sources",
                        lambda url: [{"provider": "ashby", "tenant": "example", "evidence": "https://jobs.ashbyhq.com/example"}])
    calls = []
    monkeypatch.setattr("careeros.api.app.run_source", lambda _db, sid: calls.append(sid) or {"found": 0})
    monkeypatch.setattr("careeros.api.app.rescore_all", lambda _db: calls.append("rescore") or 0)
    monkeypatch.setattr("careeros.api.app.prepare_matches", lambda _db: calls.append("prepare") or {"prepared": [], "failed": []})
    db = client.app.state.db
    fact = client.post("/api/facts", json={"kind": "skill", "subject": "Python", "evidence_source": "resume.txt",
                                           "evidence_quote": "Python"}).json()["id"]
    assert client.post(f"/api/facts/{fact}/status", json={"status": "verified"}).status_code == 200
    calls.clear()
    while run_one(db, make_handlers()):
        pass
    assert {(s["provider"], s["tenant"]) for s in client.get("/api/sources").json()} == {("lever", "direct"), ("ashby", "example")}
    job = db.one("SELECT status, result FROM worker_jobs WHERE kind='scan_careers'")
    assert job["status"] == "done" and "ashby" in job["result"]

    # Every new board (pasted directly or found by scanning) is chained into discovery, rescoring and preparation.
    ids = {r["provider"]: r["id"] for r in db.query("SELECT id, provider FROM job_sources")}
    follow = db.query("SELECT payload, status FROM worker_jobs WHERE kind='discover' ORDER BY id")
    assert [json.loads(j["payload"])["source_id"] for j in follow] == [ids["lever"], ids["ashby"]]
    assert {j["status"] for j in follow} == {"done"}
    assert calls == [ids["lever"], "rescore", "prepare", ids["ashby"], "rescore", "prepare"]
    # Rescanning the same page finds the existing board and queues nothing new.
    from careeros.discovery.careers import scan_into_sources
    scan_into_sources(db, "https://example.com/careers")
    assert db.one("SELECT COUNT(*) n FROM worker_jobs WHERE kind='discover'")["n"] == 2


def test_discover_endpoint_adds_sources(client, monkeypatch):
    monkeypatch.setattr("careeros.api.app.find_ats_sources",
                        lambda url: [{"provider": "lever", "tenant": "acme", "evidence": "https://jobs.lever.co/acme"}])
    r = client.post("/api/sources/discover", json={"url": "https://example.com/careers", "company": "Acme"})
    assert r.status_code == 200 and r.json()["added"] == [{"provider": "lever", "tenant": "acme", "confirmed": True}]
    assert client.get("/api/sources").json()[0]["company"] == "Acme"
    assert client.app.state.db.one("SELECT COUNT(*) n FROM worker_jobs WHERE kind='discover'")["n"] == 1
    monkeypatch.setattr("careeros.api.app.find_ats_sources", lambda url: [])
    assert client.post("/api/sources/discover", json={"url": "https://example.com/x"}).json()["added"] == []
