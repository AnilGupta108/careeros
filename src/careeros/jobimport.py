from __future__ import annotations

import json
import re
from typing import Any
from urllib.parse import parse_qs, urlparse

import httpx

from .db import Database
from .discovery import careers
from .discovery.adapters import (URLS, FetchError, _annual, _job, fetch_json, parse_ashby, parse_greenhouse,
                                 parse_lever)
from .discovery.ingest import upsert_jobs
from .matching import rescore_all
from .util import now_iso, sha256_text

JOB_URLS = [
    (re.compile(r"(?:job-boards|boards)\.greenhouse\.io/([A-Za-z0-9_-]+)/jobs/(\d+)"), "greenhouse"),
    (re.compile(r"jobs\.lever\.co/([A-Za-z0-9_.-]+)/([0-9a-fA-F-]{36})"), "lever"),
    (re.compile(r"jobs\.ashbyhq\.com/([A-Za-z0-9_.-]+)/([0-9a-fA-F-]{36})"), "ashby"),
]
LD_RE = re.compile(r"<script[^>]+application/ld\+json[^>]*>(.*?)</script>", re.S | re.I)


class JobImportError(ValueError):
    pass


def _manual_source(db: Database) -> dict:
    db.execute("INSERT OR IGNORE INTO job_sources (provider, tenant, company, enabled, created_at) "
               "VALUES ('manual', 'imported', '', 0, ?)", (now_iso(),))
    return db.one("SELECT * FROM job_sources WHERE provider='manual' AND tenant='imported'")


def _from_ats(url: str) -> list[dict] | None:
    """One posting from the official Greenhouse/Lever/Ashby API when the URL identifies it."""
    for pattern, provider in JOB_URLS:
        m = pattern.search(url)
        if not m:
            continue
        tenant, job_id = m.group(1), m.group(2)
        if provider == "greenhouse":
            data, _, _ = fetch_json(f"https://boards-api.greenhouse.io/v1/boards/{tenant}/jobs/{job_id}")
            return parse_greenhouse({"jobs": [data]}, tenant)
        if provider == "lever":
            data, _, _ = fetch_json(f"https://api.lever.co/v0/postings/{tenant}/{job_id}?mode=json")
            return parse_lever([data], tenant)
        data, _, _ = fetch_json(URLS["ashby"].format(t=tenant))
        return [j for j in parse_ashby(data, tenant) if j["external_id"] == job_id] or None
    # Company-hosted Greenhouse pages (e.g. careers.airbnb.com/...?gh_jid=123): accept only if the API's own job URL
    # is on the same site, so a different company with the same name is never imported by mistake.
    gh_jid = (parse_qs(urlparse(url).query).get("gh_jid") or [""])[0]
    if gh_jid.isdigit():
        tenant = careers.company_slug(url)
        try:
            data, _, _ = fetch_json(f"https://boards-api.greenhouse.io/v1/boards/{tenant}/jobs/{gh_jid}")
        except FetchError:
            return None
        if urlparse(data.get("absolute_url", "")).hostname == urlparse(url).hostname:
            return parse_greenhouse({"jobs": [data]}, tenant)
    return None


def _first(value: Any) -> Any:
    return value[0] if isinstance(value, list) and value else value


def _posting_from_ld(html: str) -> dict | None:
    for block in LD_RE.findall(html):
        try:
            data = json.loads(block.strip())
        except ValueError:
            continue
        items = data if isinstance(data, list) else data.get("@graph", [data]) if isinstance(data, dict) else []
        for item in items:
            kind = item.get("@type") if isinstance(item, dict) else None
            if kind == "JobPosting" or (isinstance(kind, list) and "JobPosting" in kind):
                return item
    return None


def _from_json_ld(url: str, client: httpx.Client | None = None) -> list[dict] | None:
    """schema.org JobPosting embedded in the page (the data employers publish for search engines)."""
    own = client is None
    client = client or httpx.Client(timeout=15, follow_redirects=False)
    try:
        final_url, html = careers._fetch_page(url, client)
    finally:
        if own:
            client.close()
    post = _posting_from_ld(html)
    if not post or not post.get("title"):
        return None
    org = _first(post.get("hiringOrganization")) or {}
    place = _first(post.get("jobLocation")) or {}
    address = (place.get("address") if isinstance(place, dict) else {}) or {}
    if isinstance(address, str):
        location = address
    else:
        location = ", ".join(str(address.get(k)) for k in ("addressLocality", "addressRegion", "addressCountry")
                             if address.get(k) and isinstance(address.get(k), str))
    salary = post.get("baseSalary") or {}
    value = salary.get("value") if isinstance(salary, dict) else {}
    value = value if isinstance(value, dict) else {"value": value}
    unit = value.get("unitText") or "YEAR"
    lo, hi = value.get("minValue", value.get("value")), value.get("maxValue", value.get("value"))
    remote = "TELECOMMUTE" in json.dumps(post.get("jobLocationType", "")).upper() or None
    job_id = str(_first(post.get("identifier")) or "")
    if isinstance(_first(post.get("identifier")), dict):
        job_id = str(_first(post.get("identifier")).get("value", ""))
    return [_job("manual", "imported", job_id or sha256_text(final_url)[:16], post.get("title"),
                 company=(org.get("name") if isinstance(org, dict) else str(org or "")) or "",
                 location=location, remote=remote,
                 employment_type=", ".join(post["employmentType"]) if isinstance(post.get("employmentType"), list) else post.get("employmentType"),
                 salary_min=_annual(lo, unit), salary_max=_annual(hi, unit),
                 salary_currency=salary.get("currency") if isinstance(salary, dict) else None,
                 url=final_url, apply_url=post.get("url") or final_url,
                 description_html=post.get("description"), posted_at=post.get("datePosted"))]


def _store(db: Database, jobs: list[dict]) -> dict:
    upsert_jobs(db, _manual_source(db), jobs, complete=False)
    j = jobs[0]
    rescore_all(db)
    row = db.one("SELECT j.id, j.title, j.company, s.score, s.verdict FROM jobs j LEFT JOIN job_scores s ON s.job_id=j.id AND s.owner_id=current_owner() "
                 "WHERE j.provider=? AND j.tenant=? AND j.external_id=?", (j["provider"], j["tenant"], j["external_id"]))
    return {"job_id": row["id"], "title": row["title"], "company": row["company"], "score": row["score"],
            "verdict": row["verdict"]}


def import_job_url(db: Database, url: str) -> dict:
    url = url.strip()
    if not url.lower().startswith(("http://", "https://")):
        raise JobImportError("enter a job posting URL starting with https://")
    try:
        jobs = _from_ats(url) or _from_json_ld(url)
    except FetchError as exc:
        raise JobImportError(f"could not read that job from the hiring system ({exc})") from exc
    except careers.CareerPageError as exc:
        raise JobImportError(str(exc)) from exc
    if not jobs:
        raise JobImportError("this page doesn't publish machine-readable job details (common on Workday and similar "
                             "sites). Open it, copy the job description, and use Paste description instead.")
    return {**_store(db, jobs), "method": "official API" if jobs[0]["provider"] != "manual" else "page data"}


def import_job_text(db: Database, title: str, company: str, description: str, url: str = "", location: str = "") -> dict:
    title, company, description = title.strip()[:300], company.strip()[:200], description.strip()
    if not title or len(description) < 80:
        raise JobImportError("enter the job title and paste the full description (at least 80 characters)")
    if url and not url.lower().startswith(("http://", "https://")):
        raise JobImportError("the job link must start with https://")
    key = sha256_text(url.strip() or f"{title}|{company}|{description[:500]}")[:16]
    job = _job("manual", "imported", key, title, company=company, location=location.strip()[:200],
               url=url.strip(), apply_url=url.strip(), description_text=description[:60000])
    return {**_store(db, [job]), "method": "pasted"}
