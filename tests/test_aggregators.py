import pytest

from careeros.discovery import adapters
from careeros.discovery.adapters import (FetchError, fetch_source, parse_arbeitnow, parse_himalayas, parse_jobicy,
                                         parse_remotive, parse_remoteok, parse_startupjobs, split_search, valid_tenant)
from careeros.discovery.ingest import run_source

from test_core import client, db  # noqa: F401


def test_search_tenants_are_validated_per_provider():
    assert valid_tenant("himalayas", "python developer@India")
    assert valid_tenant("remotive", "c++") and valid_tenant("jobicy", "node.js")
    assert valid_tenant("remoteok", "python developer@India") and valid_tenant("startupjobs", "python@in")
    assert not valid_tenant("remotive", "x/../y") and not valid_tenant("lever", "python developer")
    assert split_search("python developer@India") == ("python developer", "India")
    assert split_search("node.js") == ("node.js", "")


def test_parsers_normalize_real_response_shapes():
    rem = parse_remotive({"jobs": [{"id": 7, "url": "https://remotive.com/remote-jobs/x", "title": "Python Dev",
                                    "company_name": "Lemon", "candidate_required_location": "APAC",
                                    "job_type": "full_time", "category": "Software Development",
                                    "publication_date": "2026-12-18T17:17:18", "description": "<p>Python</p>"}]}, "python")
    assert rem[0]["company"] == "Lemon" and rem[0]["remote"] is True and rem[0]["description"] == "Python"
    assert rem[0]["apply_url"] == "https://remotive.com/remote-jobs/x"

    arb = parse_arbeitnow({"data": [
        {"slug": "a-1", "company_name": "Two", "title": "Python Engineer", "remote": False, "url": "https://www.arbeitnow.com/jobs/a-1",
         "job_types": ["full time"], "location": "Cologne", "created_at": 1797852688, "description": "Python", "tags": []},
        {"slug": "b-2", "company_name": "Two", "title": "Sales", "remote": True, "url": "u", "job_types": [],
         "location": "Berlin", "created_at": 1797852688, "description": "Sell", "tags": []}]}, "python")
    assert [j["external_id"] for j in arb] == ["a-1"] and arb[0]["posted_at"].startswith("2026")

    him = parse_himalayas({"jobs": [{"guid": "https://himalayas.app/companies/i/jobs/p", "title": "Senior Python Developer",
                                     "companyName": "ITHR", "locationRestrictions": ["India"], "employmentType": "Full Time",
                                     "minSalary": None, "maxSalary": None, "currency": None, "pubDate": 1796749442,
                                     "applicationLink": "https://himalayas.app/companies/i/jobs/p/apply", "description": "<b>Py</b>"}]}, "python")
    assert him[0]["location"] == "India" and him[0]["apply_url"].endswith("/apply")

    job = parse_jobicy({"jobs": [{"id": 170250, "url": "https://jobicy.com/jobs/170250", "jobTitle": "LLM Engineer",
                                  "companyName": "EverAI", "jobGeo": "Ukraine", "jobTypeSlugs": ["contract"],
                                  "salaryMin": 75000, "salaryMax": 125000, "salaryCurrency": "EUR",
                                  "pubDate": "2026-12-21T10:40:35+00:00", "jobDescription": "<p>LLM</p>"}]}, "llm")
    assert job[0]["salary_min"] == 75000 and job[0]["salary_currency"] == "EUR" and job[0]["title"] == "LLM Engineer"


def test_remoteok_and_startupjobs_parsers_keep_source_links_and_normalize_fields():
    remote = parse_remoteok([
        {"legal": "API terms; link back and credit Remote OK"},
        {"id": "42", "position": "Python Developer", "company": "Acme", "location": "India",
         "tags": ["python"], "url": "https://remoteok.com/remote-jobs/42", "apply_url": "https://remoteok.com/remote-jobs/42",
         "description": "<p>Build Python services</p>", "salary_min": 80000, "salary_max": 120000},
        {"id": "43", "position": "Python Developer", "company": "Elsewhere", "location": "Brazil",
         "tags": ["python"], "url": "https://remoteok.com/remote-jobs/43", "description": "Python"},
        {"id": "44", "position": "Python Developer", "company": "Bad Link", "location": "India",
         "tags": ["python"], "url": "javascript:alert(1)", "description": "Python"},
        {"id": "45", "position": "Marketing Lead", "company": "Acme", "location": "India",
         "tags": ["marketing"], "url": "https://remoteok.com/remote-jobs/45", "description": "Work with Python developers"},
    ], "python developer@India")
    assert len(remote) == 1
    assert remote[0]["external_id"] == "42" and remote[0]["remote"] is True
    assert remote[0]["apply_url"] == remote[0]["url"] and remote[0]["description"] == "Build Python services"

    startups = parse_startupjobs({"data": [
        {"id": 8, "title": "Python Engineer", "url": "https://startup.jobs/jobs/8",
         "published_at": "2026-12-21T12:00:00Z", "workplace_type": "remote", "employment_type": "full-time",
         "location": {"city": "Bengaluru", "country": "India", "country_code": "IN"},
         "company": {"name": "Seed Co"}, "roles": [{"title": "Engineering"}],
         "salary_data": {"min": 100, "max": 200, "currency": "USD", "interval": "biweekly"},
         "description_html": "<p>Python</p>"},
        {"id": 9, "title": "Missing URL", "company": {"name": "Seed Co"}},
        {"id": 10, "title": "Untrusted URL", "url": "https://malicious.example/job"},
    ]}, "python@in")
    assert len(startups) == 1
    assert startups[0]["apply_url"] == "https://startup.jobs/jobs/8"
    assert startups[0]["salary_min"] == 2600 and startups[0]["salary_currency"] == "USD"
    assert startups[0]["location"] == "Bengaluru, India" and startups[0]["remote"] is True


def test_aggregator_fetch_builds_encoded_queries_and_is_never_complete(monkeypatch):
    urls = []
    monkeypatch.setattr(adapters, "fetch_json", lambda url, client=None, etag=None: (urls.append(url) or {"jobs": []}, None, False))
    jobs, _, complete = fetch_source("himalayas", "python developer@India")
    assert jobs == [] and complete is False
    assert "q=python+developer" in urls[0] and "country=India" in urls[0]
    fetch_source("jobicy", "c++@india")
    assert "tag=c%2B%2B" in urls[-1] and "geo=india" in urls[-1]
    with pytest.raises(FetchError):
        fetch_source("remotive", "bad/../tenant")


def test_remoteok_filters_feed_locally_and_startupjobs_uses_bearer_key_and_bounded_pages(monkeypatch):
    requests = []
    pages = [
        {"data": [{"id": 1, "title": "Python", "url": "https://startup.jobs/jobs/1"}],
         "has_more": True, "next_cursor": 50},
        {"data": [{"id": 2, "title": "Python", "url": "https://startup.jobs/jobs/2"}],
         "has_more": False, "next_cursor": None},
    ]

    def fake_fetch(url, client=None, etag=None, headers=None):
        requests.append((url, headers))
        if "remoteok.com" in url:
            return ([{"legal": "terms"}, {"id": "1", "position": "Python Developer", "company": "Acme",
                                          "location": "India", "tags": ["python"], "url": "https://remoteok.com/jobs/1"}],
                    None, False)
        return pages[len([r for r in requests if "startup.jobs" in r[0]]) - 1], None, False

    monkeypatch.setattr(adapters, "fetch_json", fake_fetch)
    adapters.set_credential_lookup({"api:startupjobs_api_key": "startup-secret",
                                    "api:himalayas_api_key": "himalayas-secret"}.get)
    try:
        remote, _, complete = fetch_source("remoteok", "python developer@India")
        assert len(remote) == 1 and not complete
        assert requests[0][0] == "https://remoteok.com/api"

        startups, _, complete = fetch_source("startupjobs", "python developer@in")
        assert [job["external_id"] for job in startups] == ["1", "2"] and not complete
        assert requests[1][1] == {"Authorization": "Bearer startup-secret"}
        assert "q=python+developer" in requests[1][0] and "country=IN" in requests[1][0]
        assert "workplace_type=remote" in requests[1][0]
        assert "starting_after=50" in requests[2][0]

        fetch_source("himalayas", "python@India")
        assert requests[3][1] == {"Authorization": "Bearer himalayas-secret"}
    finally:
        adapters.set_credential_lookup(lambda name: None)


def test_startupjobs_requires_an_admin_configured_key():
    adapters.set_credential_lookup(lambda name: None)
    with pytest.raises(FetchError, match="free API key"):
        fetch_source("startupjobs", "developer@in")


def test_startupjobs_admin_key_is_vaulted_and_test_connection_uses_it(client, monkeypatch):
    assert client.put("/api/admin/apis/startupjobs", json={"api_key": "startup-secret"}).json()["configured"]
    assert "startup-secret" not in client.get("/api/admin/ai").text
    requests = []
    monkeypatch.setattr(adapters, "fetch_json", lambda url, client=None, etag=None, headers=None:
                        (requests.append((url, headers)) or {"data": [], "has_more": False}, None, False))
    result = client.post("/api/admin/apis/startupjobs/test")
    assert result.status_code == 200 and result.json()["ok"]
    assert requests[0][1] == {"Authorization": "Bearer startup-secret"}
    assert not client.delete("/api/admin/apis/startupjobs").json()["configured"]


def test_provider_refresh_interval_is_shared_across_searches(db, monkeypatch):
    calls = []
    monkeypatch.setattr("careeros.discovery.ingest.fetch_source",
                        lambda p, t, e=None, c=None: (calls.append(t) or [], None, False))
    for keyword in ("python", "fastapi"):
        db.execute("INSERT INTO job_sources (provider, tenant, created_at) VALUES ('remotive', ?, 'x')", (keyword,))
    ids = [r["id"] for r in db.query("SELECT id FROM job_sources ORDER BY id")]
    run_source(db, ids[0])
    skipped = run_source(db, ids[1])
    assert calls == ["python"] and skipped["skipped"] == "rate_limit"
    # Once the provider window has passed, the next search runs.
    db.execute("UPDATE job_sources SET last_run_at='2000-01-01T00:00:00Z'")
    run_source(db, ids[1])
    assert calls == ["python", "fastapi"]


def test_search_sources_can_be_added_through_api(client):
    r = client.post("/api/sources/bulk", json={"text": "himalayas:python developer@India\nremotive:fastapi\nlever:bad tenant"}).json()
    assert r["added"] == 2 and r["rejected"] == ["lever:bad tenant"]
    queued = client.app.state.db.query("SELECT payload FROM worker_jobs WHERE kind='discover'")
    assert len(queued) == 2  # each new search starts fetching without a manual click
    providers = client.get("/api/providers").json()
    assert {"remotive", "arbeitnow", "himalayas", "jobicy", "remoteok", "startupjobs"} <= set(providers)
