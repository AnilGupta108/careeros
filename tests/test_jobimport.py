import json

import httpx
import pytest

from careeros import jobimport
from careeros.discovery.adapters import FetchError
from careeros.jobimport import JobImportError, import_job_text, import_job_url

from test_core import client, db  # noqa: F401

DESC = "We are hiring a Python engineer to build FastAPI services. 2+ years of experience with Python and Docker required."


def _html(page):
    return httpx.Client(transport=httpx.MockTransport(lambda r: httpx.Response(200, text=page, headers={"content-type": "text/html"})))


def test_greenhouse_job_url_uses_official_api_and_dedupes(db, monkeypatch):
    calls = []
    gh = {"id": 42, "title": "Python Engineer", "company_name": "GitLab", "location": {"name": "Remote, India"},
          "absolute_url": "https://job-boards.greenhouse.io/gitlab/jobs/42", "content": "&lt;p&gt;" + DESC + "&lt;/p&gt;"}
    monkeypatch.setattr(jobimport, "fetch_json", lambda url, *a, **k: (calls.append(url) or gh, None, False))
    out = import_job_url(db, "https://job-boards.greenhouse.io/gitlab/jobs/42")
    assert calls == ["https://boards-api.greenhouse.io/v1/boards/gitlab/jobs/42"]
    assert out["method"] == "official API" and out["title"] == "Python Engineer" and out["company"] == "GitLab"
    assert import_job_url(db, "https://job-boards.greenhouse.io/gitlab/jobs/42")["job_id"] == out["job_id"]
    assert db.one("SELECT COUNT(*) n FROM jobs")["n"] == 1
    assert db.one("SELECT enabled FROM job_sources WHERE provider='manual'")["enabled"] == 0  # never polled


def test_company_hosted_gh_jid_requires_matching_site(db, monkeypatch):
    other = {"id": 7, "title": "SWE", "absolute_url": "https://boards.greenhouse.io/acme/jobs/7", "content": DESC}
    monkeypatch.setattr(jobimport, "fetch_json", lambda url, *a, **k: (other, None, False))
    monkeypatch.setattr(jobimport, "_from_json_ld", lambda url: None)
    with pytest.raises(JobImportError, match="Paste description"):
        import_job_url(db, "https://careers.acme.com/positions/7?gh_jid=7")  # API job lives elsewhere: not trusted
    same = {**other, "absolute_url": "https://careers.acme.com/positions/7?gh_jid=7"}
    monkeypatch.setattr(jobimport, "fetch_json", lambda url, *a, **k: (same, None, False))
    assert import_job_url(db, "https://careers.acme.com/positions/7?gh_jid=7")["method"] == "official API"


def test_json_ld_job_posting_is_parsed_with_annual_salary(db, monkeypatch):
    monkeypatch.setattr("careeros.discovery.careers._public_host", lambda host: True)
    ld = {"@context": "https://schema.org", "@graph": [{"@type": "WebPage"}, {
        "@type": "JobPosting", "title": "ML Engineer", "description": "<p>" + DESC + "</p>",
        "hiringOrganization": {"@type": "Organization", "name": "Example Labs"},
        "jobLocation": [{"@type": "Place", "address": {"addressLocality": "Bengaluru", "addressCountry": "IN"}}],
        "jobLocationType": "TELECOMMUTE", "employmentType": ["FULL_TIME"], "datePosted": "2026-12-01",
        "baseSalary": {"@type": "MonetaryAmount", "currency": "INR", "value": {"minValue": 100000, "maxValue": 150000, "unitText": "MONTH"}}}]}
    page = f'<html><script type="application/ld+json">{json.dumps(ld)}</script></html>'
    jobs = jobimport._from_json_ld("https://jobs.example.com/ml-1", client=_html(page))
    j = jobs[0]
    assert (j["title"], j["company"], j["location"], j["remote"]) == ("ML Engineer", "Example Labs", "Bengaluru, IN", True)
    assert (j["salary_min"], j["salary_max"], j["salary_currency"]) == (1_200_000, 1_800_000, "INR")
    assert "FastAPI" in j["description"] and j["employment_type"] == "FULL_TIME"
    assert jobimport._from_json_ld("https://jobs.example.com/x", client=_html("<html>no data</html>")) is None


def test_pasted_description_imports_any_job(db):
    out = import_job_text(db, "Maintenance Technician", "3M", DESC, "https://careers.3m.com/en/job/1", "Little Rock")
    assert out["method"] == "pasted" and out["company"] == "3M"
    job = db.one("SELECT url, apply_url, description, location FROM jobs WHERE id=?", (out["job_id"],))
    assert job["apply_url"] == "https://careers.3m.com/en/job/1" and job["description"] == DESC
    with pytest.raises(JobImportError):
        import_job_text(db, "", "3M", DESC)
    with pytest.raises(JobImportError):
        import_job_text(db, "Role", "3M", "too short")


def test_import_endpoint_and_errors(client, monkeypatch):
    r = client.post("/api/jobs/import", json={"title": "Python Engineer", "company": "Acme", "description": DESC})
    assert r.status_code == 200 and r.json()["job_id"]
    assert client.post("/api/jobs/import", json={"url": "ftp://x"}).status_code == 400
    monkeypatch.setattr(jobimport, "_from_json_ld", lambda url: None)
    msg = client.post("/api/jobs/import", json={"url": "https://wd1.myworkdayjobs.com/x/job/1"}).json()["detail"]
    assert "Paste description" in msg
    assert all(s["provider"] != "manual" for s in client.get("/api/sources").json())
    no_csrf = client.__class__(client.app, base_url="http://testserver", cookies=client.cookies)
    assert no_csrf.post("/api/jobs/import", json={"title": "x", "description": DESC}).status_code == 403
