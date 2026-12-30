from __future__ import annotations

import json
import re
import time
from datetime import datetime, timezone
from typing import Any, Callable
from urllib.parse import urlencode, urlparse

import httpx

from ..util import html_to_text, injection_flags, now_iso, sha256_text

USER_AGENT = "CareerOS/0.1 (personal job-search tool; polite public-API client)"
MAX_BYTES = 12 * 1024 * 1024
MIN_INTERVAL = 1.0
_last_call: dict[str, float] = {}


class FetchError(Exception):
    pass


def fetch_json(url: str, client: httpx.Client | None = None, etag: str | None = None,
               headers: dict[str, str] | None = None) -> tuple[Any, str | None, bool]:
    """GET JSON with TLS verification, per-host pacing, a size cap, and ETag support.

    Returns (data, etag, not_modified). 403/429 are surfaced as errors; no evasion or retry through other routes.
    """
    host = urlparse(url).hostname or ""
    wait = MIN_INTERVAL - (time.monotonic() - _last_call.get(host, 0))
    if wait > 0:
        time.sleep(wait)
    _last_call[host] = time.monotonic()
    own = client is None
    client = client or httpx.Client(timeout=30, follow_redirects=True, headers={"User-Agent": USER_AGENT})
    request_headers = dict(headers or {})
    if etag:
        request_headers["If-None-Match"] = etag
    try:
        with client.stream("GET", url, headers=request_headers) as resp:
            if resp.status_code == 304:
                return None, etag, True
            if resp.status_code in (403, 429):
                raise FetchError(f"blocked or rate limited (HTTP {resp.status_code}); stopping, not retrying")
            if resp.status_code != 200:
                raise FetchError(f"HTTP {resp.status_code}")
            chunks, size = [], 0
            for chunk in resp.iter_bytes():
                size += len(chunk)
                if size > MAX_BYTES:
                    raise FetchError("response exceeds size cap")
                chunks.append(chunk)
            return json.loads(b"".join(chunks)), resp.headers.get("etag"), False
    except httpx.HTTPError as exc:
        raise FetchError(f"network error: {exc.__class__.__name__}") from exc
    except json.JSONDecodeError as exc:
        raise FetchError("response was not JSON") from exc
    finally:
        if own:
            client.close()


def _iso_from_ms(ms: Any) -> str | None:
    try:
        return datetime.fromtimestamp(int(ms) / 1000, timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    except (TypeError, ValueError, OverflowError, OSError):
        return None


def _job(provider: str, tenant: str, ext_id: Any, title: Any, **kw: Any) -> dict:
    description = html_to_text(kw.pop("description_html", None)) or (kw.pop("description_text", "") or "")
    kw.pop("description_text", None)
    job = {
        "provider": provider, "tenant": tenant, "external_id": str(ext_id), "title": str(title or "").strip(),
        "company": "", "location": "", "remote": None, "employment_type": None, "department": None,
        "salary_min": None, "salary_max": None, "salary_currency": None, "url": "", "apply_url": "",
        "posted_at": None, "source_updated_at": None, "listed": True,
    }
    job.update({k: v for k, v in kw.items() if v is not None})
    job["description"] = description[:60000]
    job["injection_flags"] = injection_flags(description)
    job["content_hash"] = sha256_text("|".join(str(job.get(k)) for k in
                                              ("title", "location", "description", "url", "employment_type", "salary_min", "salary_max")))
    return job


def parse_greenhouse(data: dict, tenant: str) -> list[dict]:
    out = []
    for j in data.get("jobs", []):
        out.append(_job("greenhouse", tenant, j["id"], j.get("title"), company=j.get("company_name") or "",
                        location=(j.get("location") or {}).get("name", ""), url=j.get("absolute_url", ""),
                        apply_url=j.get("absolute_url", ""), description_html=j.get("content"),
                        department=", ".join(d.get("name", "") for d in j.get("departments") or []) or None,
                        posted_at=j.get("first_published"), source_updated_at=j.get("updated_at")))
    return out


def parse_lever(data: list, tenant: str) -> list[dict]:
    out = []
    for j in data:
        cat, sal = j.get("categories") or {}, j.get("salaryRange") or {}
        wt = j.get("workplaceType")
        out.append(_job("lever", tenant, j["id"], j.get("text"), location=cat.get("location") or "",
                        employment_type=cat.get("commitment"), department=cat.get("department") or cat.get("team"),
                        remote=True if wt == "remote" else (False if wt in ("on-site", "hybrid") else None),
                        url=j.get("hostedUrl", ""), apply_url=j.get("applyUrl", ""),
                        description_text=j.get("descriptionPlain") or html_to_text(j.get("description")),
                        salary_min=sal.get("min"), salary_max=sal.get("max"), salary_currency=sal.get("currency"),
                        posted_at=_iso_from_ms(j.get("createdAt"))))
    return out


def parse_ashby(data: dict, tenant: str) -> list[dict]:
    out = []
    for j in data.get("jobs", []):
        if j.get("isListed") is False:
            continue
        out.append(_job("ashby", tenant, j["id"], j.get("title"), location=j.get("location") or "",
                        remote=j.get("isRemote"), employment_type=j.get("employmentType"),
                        department=j.get("department") or j.get("team"), url=j.get("jobUrl", ""),
                        apply_url=j.get("applyUrl", ""),
                        description_text=j.get("descriptionPlain") or html_to_text(j.get("descriptionHtml")),
                        posted_at=j.get("publishedAt")))
    return out


def parse_smartrecruiters(data: dict, tenant: str) -> list[dict]:
    out = []
    for j in data.get("content", []):
        loc = j.get("location") or {}
        out.append(_job("smartrecruiters", tenant, j["id"], j.get("name"),
                        company=(j.get("company") or {}).get("name", ""),
                        location=loc.get("fullLocation") or ", ".join(filter(None, [loc.get("city"), loc.get("country")])),
                        remote=loc.get("remote"), department=(j.get("department") or {}).get("label"),
                        employment_type=(j.get("typeOfEmployment") or {}).get("label"),
                        url=f"https://jobs.smartrecruiters.com/{tenant}/{j['id']}", posted_at=j.get("releasedDate")))
    return out


def parse_workable(data: dict, tenant: str) -> list[dict]:
    out = []
    for j in data.get("jobs", []):
        ext = j.get("shortcode") or j.get("id") or j.get("code")
        if not ext:
            continue
        out.append(_job("workable", tenant, ext, j.get("title"), company=data.get("name", ""),
                        location=j.get("location") if isinstance(j.get("location"), str) else
                        ", ".join(filter(None, [(j.get("location") or {}).get("city"), (j.get("location") or {}).get("country")])),
                        remote=j.get("telecommuting"), employment_type=j.get("employment_type"),
                        department=j.get("department"), url=j.get("url", ""), apply_url=j.get("application_url", ""),
                        description_html=j.get("description"), posted_at=j.get("published_on") or j.get("created_at")))
    return out


def parse_recruitee(data: dict, tenant: str) -> list[dict]:
    out = []
    for j in data.get("offers", []):
        if j.get("status") not in (None, "published"):
            continue
        out.append(_job("recruitee", tenant, j["id"], j.get("title"), company=j.get("company_name") or "",
                        location=j.get("location") or "", remote=j.get("remote"),
                        employment_type=j.get("employment_type_code"), department=j.get("department"),
                        url=j.get("careers_url", ""), apply_url=j.get("careers_apply_url", ""),
                        description_html=j.get("description"), posted_at=j.get("published_at")))
    return out


def _num(value: Any) -> float | None:
    try:
        return float(value) if value not in (None, "") else None
    except (TypeError, ValueError):
        return None


PERIOD_FACTOR = {"year": 1, "yearly": 1, "annual": 1, "annually": 1, "month": 12, "monthly": 12,
                 "week": 52, "weekly": 52, "day": 260, "daily": 260, "hour": 2080, "hourly": 2080}
PERIOD_FACTOR.update({"biweekly": 26, "fortnightly": 26})


def _annual(value: Any, period: Any) -> float | None:
    """Normalise a salary to a yearly amount; unknown periods are dropped rather than guessed."""
    amount = _num(value)
    factor = PERIOD_FACTOR.get(str(period or "year").strip().lower())
    return None if amount is None or factor is None else amount * factor


def parse_remotive(data: dict, tenant: str) -> list[dict]:
    return [_job("remotive", tenant, j["id"], j.get("title"), company=j.get("company_name") or "",
                 location=j.get("candidate_required_location") or "", remote=True, employment_type=j.get("job_type"),
                 department=j.get("category"), url=j.get("url", ""), apply_url=j.get("url", ""),
                 description_html=j.get("description"), posted_at=j.get("publication_date"))
            for j in data.get("jobs", []) if j.get("id") is not None]


def parse_arbeitnow(data: dict, tenant: str) -> list[dict]:
    keyword = split_search(tenant)[0].casefold()
    out = []
    for j in data.get("data", []):
        haystack = " ".join([j.get("title") or "", j.get("description") or "", " ".join(j.get("tags") or [])]).casefold()
        if not j.get("slug") or (keyword != "all" and keyword not in haystack):
            continue
        out.append(_job("arbeitnow", tenant, j["slug"], j.get("title"), company=j.get("company_name") or "",
                        location=j.get("location") or "", remote=bool(j.get("remote")),
                        employment_type=", ".join(j.get("job_types") or []) or None, url=j.get("url", ""),
                        apply_url=j.get("url", ""), description_html=j.get("description"),
                        posted_at=_iso_from_ms(int(j["created_at"]) * 1000) if j.get("created_at") else None))
    return out


def parse_himalayas(data: dict, tenant: str) -> list[dict]:
    out = []
    for j in data.get("jobs", []):
        if not j.get("guid"):
            continue
        out.append(_job("himalayas", tenant, j["guid"], j.get("title"), company=j.get("companyName") or "",
                        location=", ".join(j.get("locationRestrictions") or []) or "Worldwide", remote=True,
                        employment_type=j.get("employmentType"), salary_min=_annual(j.get("minSalary"), j.get("salaryPeriod")),
                        salary_max=_annual(j.get("maxSalary"), j.get("salaryPeriod")), salary_currency=j.get("currency"),
                        url=j["guid"], apply_url=j.get("applicationLink") or j["guid"],
                        description_html=j.get("description"),
                        posted_at=_iso_from_ms(int(j["pubDate"]) * 1000) if j.get("pubDate") else None))
    return out


def parse_jobicy(data: dict, tenant: str) -> list[dict]:
    return [_job("jobicy", tenant, j["id"], j.get("jobTitle"), company=j.get("companyName") or "",
                 location=j.get("jobGeo") or "", remote=True,
                 employment_type=", ".join(j.get("jobTypeSlugs") or []) or None,
                 salary_min=_annual(j.get("salaryMin"), j.get("salaryPeriod")), salary_max=_annual(j.get("salaryMax"), j.get("salaryPeriod")),
                 salary_currency=j.get("salaryCurrency"), url=j.get("url", ""), apply_url=j.get("url", ""),
                 description_html=j.get("jobDescription"), posted_at=j.get("pubDate"))
            for j in data.get("jobs", []) if j.get("id") is not None]


def parse_remoteok(data: list, tenant: str) -> list[dict]:
    keyword, place = split_search(tenant)
    terms = [term.casefold() for term in keyword.split() if term]
    place = place.casefold()
    out = []
    for j in data:
        if not isinstance(j, dict) or j.get("id") is None or j.get("legal"):
            continue
        title = str(j.get("position") or "")
        location = str(j.get("location") or "")
        haystack = " ".join([title, str(j.get("company") or ""), " ".join(j.get("tags") or [])]).casefold()
        if keyword.casefold() != "all" and any(term not in haystack for term in terms):
            continue
        if place and location and place not in location.casefold() and not any(
                region in location.casefold() for region in ("worldwide", "anywhere", "global")):
            continue
        job_url = _provider_url(j.get("url"), {"remoteok.com", "www.remoteok.com"})
        if not job_url:
            continue
        out.append(_job("remoteok", tenant, j["id"], title, company=j.get("company") or "",
                        location=location, remote=True, department=", ".join(j.get("tags") or []) or None,
                        url=job_url, apply_url=job_url,
                        description_html=j.get("description"), salary_min=_num(j.get("salary_min")),
                        salary_max=_num(j.get("salary_max")), posted_at=j.get("date")))
    return out


def _provider_url(value: Any, hosts: set[str]) -> str:
    parsed = urlparse(str(value or ""))
    host = (parsed.hostname or "").lower().rstrip(".")
    if parsed.scheme.lower() != "https" or host not in hosts or parsed.username or parsed.password:
        return ""
    try:
        if parsed.port not in (None, 443):
            return ""
    except ValueError:
        return ""
    return str(value)


STARTUP_COUNTRY_CODES = {
    "india": "IN", "united states": "US", "usa": "US", "us": "US", "united kingdom": "GB", "uk": "GB",
    "canada": "CA", "australia": "AU", "germany": "DE", "france": "FR", "netherlands": "NL",
    "singapore": "SG", "new zealand": "NZ", "brazil": "BR", "mexico": "MX",
}


def parse_startupjobs(data: dict, tenant: str) -> list[dict]:
    out = []
    for j in data.get("data", []):
        job_url = _provider_url(j.get("url"), {"startup.jobs", "www.startup.jobs"})
        if j.get("id") is None or not job_url:
            continue
        company = j.get("company") or {}
        location = j.get("location") or {}
        location_text = ", ".join(filter(None, [location.get("city"), location.get("state"),
                                                 location.get("country")]))
        salary = j.get("salary_data") or {}
        workplace = j.get("workplace_type")
        out.append(_job("startupjobs", tenant, j["id"], j.get("title"), company=company.get("name") or "",
                        location=location_text or location.get("country_code") or "",
                        remote=True if workplace == "remote" else (False if workplace else None),
                        employment_type=j.get("employment_type"),
                        department=", ".join(role.get("title", "") for role in j.get("roles") or []) or None,
                        url=job_url, apply_url=job_url, description_html=j.get("description_html"),
                        salary_min=_annual(salary.get("min"), salary.get("interval")),
                        salary_max=_annual(salary.get("max"), salary.get("interval")),
                        salary_currency=salary.get("currency"), posted_at=j.get("published_at")))
    return out


TENANT_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,80}$")
SEARCH_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9 .+#_-]{0,80}(?:@[A-Za-z][A-Za-z .-]{1,40})?$")

# Keyword-search job APIs (no key). Each is polled no more often than its interval, shared across all its searches,
# and results are partial, so a missing job is never treated as closed. Terms: link back / attribute the source and
# keep apply links unchanged (Remotive, Himalayas); see docs/integrations/resource_catalogue.md.
SEARCH_PROVIDERS: dict[str, dict] = {
    "remotive": {"url": "https://remotive.com/api/remote-jobs", "q": "search", "geo": None, "interval": 6 * 3600},
    "arbeitnow": {"url": "https://www.arbeitnow.com/api/job-board-api", "q": None, "geo": None, "interval": 3600},
    "himalayas": {"url": "https://himalayas.app/jobs/api/search", "q": "q", "geo": "country", "interval": 3600},
    "jobicy": {"url": "https://jobicy.com/api/jobs", "q": "tag", "geo": "geo", "interval": 3600, "extra": {"count": 100}},
    # Remote OK publishes one global feed; keyword and country filtering happen locally.
    "remoteok": {"url": "https://remoteok.com/api", "q": None, "geo": None, "interval": 6 * 3600},
    # Free API key required. Search only remote roles; first three pages are a bounded, partial result set.
    "startupjobs": {"url": "https://api.startup.jobs/v1/jobs", "q": "q", "geo": "country", "interval": 3600,
                    "extra": {"workplace_type": "remote", "limit": 50}},
    # Needs a free app ID/key (Admin → AI & APIs). Terms allow personal job search; listings are credited to Adzuna.
    "adzuna": {"url": "https://api.adzuna.com/v1/api/jobs", "q": "what", "geo": None, "interval": 3600},
}
ADZUNA_CURRENCY = {"in": "INR", "gb": "GBP", "us": "USD", "ca": "CAD", "au": "AUD", "de": "EUR", "fr": "EUR", "nl": "EUR",
                   "it": "EUR", "es": "EUR", "at": "EUR", "be": "EUR", "sg": "SGD", "nz": "NZD", "za": "ZAR", "br": "BRL",
                   "mx": "MXN", "pl": "PLN", "ch": "CHF"}
_credential: Callable[[str], str | None] = lambda name: None


def set_credential_lookup(lookup: Callable[[str], str | None]) -> None:
    """Called once at app start so adapters can read API keys from the encrypted Vault without importing it."""
    global _credential
    _credential = lookup


def parse_adzuna(data: dict, tenant: str) -> list[dict]:
    country = (split_search(tenant)[1] or "in").lower()
    out = []
    for j in data.get("results", []):
        if j.get("id") is None:
            continue
        out.append(_job("adzuna", tenant, j["id"], re.sub(r"</?strong>|\*\*", "", str(j.get("title") or "")),
                        company=(j.get("company") or {}).get("display_name") or "",
                        location=(j.get("location") or {}).get("display_name") or "",
                        employment_type=j.get("contract_time") or j.get("contract_type"),
                        salary_min=_num(j.get("salary_min")), salary_max=_num(j.get("salary_max")),
                        salary_currency=ADZUNA_CURRENCY.get(country) if j.get("salary_min") or j.get("salary_max") else None,
                        url=j.get("redirect_url", ""), apply_url=j.get("redirect_url", ""),
                        description_text=j.get("description") or "", posted_at=j.get("created")))
    return out


def split_search(tenant: str) -> tuple[str, str]:
    keyword, _, place = tenant.partition("@")
    return keyword.strip(), place.strip()


def valid_tenant(provider: str, tenant: str) -> bool:
    return bool((SEARCH_RE if provider in SEARCH_PROVIDERS else TENANT_RE).match(tenant or ""))

URLS: dict[str, str] = {
    "greenhouse": "https://boards-api.greenhouse.io/v1/boards/{t}/jobs?content=true",
    "lever": "https://api.lever.co/v0/postings/{t}?mode=json",
    "ashby": "https://api.ashbyhq.com/posting-api/job-board/{t}?includeCompensation=true",
    "smartrecruiters": "https://api.smartrecruiters.com/v1/companies/{t}/postings?limit=100&offset={o}",
    "workable": "https://apply.workable.com/api/v1/widget/accounts/{t}?details=true",
    "recruitee": "https://{t}.recruitee.com/api/offers/",
    **{name: spec["url"] for name, spec in SEARCH_PROVIDERS.items()},
}
PARSERS: dict[str, Callable[[Any, str], list[dict]]] = {
    "greenhouse": parse_greenhouse, "lever": parse_lever, "ashby": parse_ashby,
    "smartrecruiters": parse_smartrecruiters, "workable": parse_workable, "recruitee": parse_recruitee,
    "remotive": parse_remotive, "arbeitnow": parse_arbeitnow, "himalayas": parse_himalayas, "jobicy": parse_jobicy,
    "remoteok": parse_remoteok, "startupjobs": parse_startupjobs, "adzuna": parse_adzuna,
}

DETECT = [
    (re.compile(r"boards\.greenhouse\.io/embed/job_board(?:/js)?\?(?:[^#\s\"']*&)?for=([^&#\s\"']+)"), "greenhouse"),
    (re.compile(r"boards(?:-api)?\.greenhouse\.io/(?!embed/)(?:v1/boards/)?([^/?#]+)"), "greenhouse"),
    (re.compile(r"job-boards\.greenhouse\.io/([^/?#]+)"), "greenhouse"),
    (re.compile(r"jobs\.lever\.co/([^/?#]+)"), "lever"),
    (re.compile(r"jobs\.ashbyhq\.com/([^/?#]+)"), "ashby"),
    (re.compile(r"(?:jobs|careers)\.smartrecruiters\.com/([^/?#]+)"), "smartrecruiters"),
    (re.compile(r"apply\.workable\.com/([^/?#]+)"), "workable"),
    (re.compile(r"([A-Za-z0-9-]+)\.recruitee\.com"), "recruitee"),
]


def detect_provider(url: str) -> tuple[str, str] | None:
    for pattern, provider in DETECT:
        m = pattern.search(url)
        if m and TENANT_RE.match(m.group(1)):
            return provider, m.group(1)
    return None


def fetch_source(provider: str, tenant: str, etag: str | None = None,
                 client: httpx.Client | None = None) -> tuple[list[dict] | None, str | None, bool]:
    """Return (jobs, etag, complete). jobs is None when the source was not modified."""
    if provider not in URLS:
        raise FetchError(f"unsupported provider {provider}")
    if not valid_tenant(provider, tenant):
        raise FetchError("invalid tenant")
    if provider == "adzuna":
        keyword, place = split_search(tenant)
        country = (place or "in").lower()
        if country not in ADZUNA_CURRENCY:
            raise FetchError(f"Adzuna country must be a code like in, gb or us (got '{place}')")
        app_id, app_key = _credential("api:adzuna_app_id"), _credential("api:adzuna_app_key")
        if not app_id or not app_key:
            raise FetchError("Adzuna needs an app ID and key: add them in Admin → AI & APIs")
        params = {"app_id": app_id, "app_key": app_key, "results_per_page": 50, "content-type": "application/json"}
        if keyword.casefold() != "all":
            params["what"] = keyword
        data, _, _ = fetch_json(f"{SEARCH_PROVIDERS['adzuna']['url']}/{country}/search/1?{urlencode(params)}", client)
        return parse_adzuna(data, tenant), None, False
    if provider == "startupjobs":
        keyword, place = split_search(tenant)
        api_key = _credential("api:startupjobs_api_key")
        if not api_key:
            raise FetchError("Startup Jobs needs a free API key: add it in Admin → AI & APIs")
        params = dict(SEARCH_PROVIDERS[provider]["extra"])
        if keyword.casefold() != "all":
            params["q"] = keyword
        if place:
            country = STARTUP_COUNTRY_CODES.get(place.casefold(), place.upper())
            if not re.fullmatch(r"[A-Z]{2}", country):
                raise FetchError("Startup Jobs location must be a country or ISO 3166-1 alpha-2 code")
            params["country"] = country
        headers = {"Authorization": f"Bearer {api_key}"}
        jobs, cursor = [], None
        for _ in range(3):
            if cursor is not None:
                params["starting_after"] = cursor
            data, _, _ = fetch_json(f"{SEARCH_PROVIDERS[provider]['url']}?{urlencode(params)}", client,
                                    headers=headers)
            jobs.extend(parse_startupjobs(data, tenant))
            if not data.get("has_more") or data.get("next_cursor") is None:
                break
            cursor = data["next_cursor"]
        return jobs, None, False
    if provider in SEARCH_PROVIDERS:
        spec, (keyword, place) = SEARCH_PROVIDERS[provider], split_search(tenant)
        params = dict(spec.get("extra", {}))
        if spec["q"] and keyword.casefold() != "all":
            params[spec["q"]] = keyword
        if spec["geo"] and place:
            params[spec["geo"]] = place
        url = spec["url"] + ("?" + urlencode(params) if params else "")
        headers = {}
        if provider == "himalayas":
            api_key = _credential("api:himalayas_api_key")
            if api_key:
                headers["Authorization"] = f"Bearer {api_key}"
        data, _, _ = fetch_json(url, client, headers=headers) if headers else fetch_json(url, client)
        return PARSERS[provider](data, tenant), None, False
    if not TENANT_RE.match(tenant):
        raise FetchError("invalid tenant")
    if provider == "smartrecruiters":
        jobs, offset = [], 0
        while offset < 5000:
            data, _, _ = fetch_json(URLS[provider].format(t=tenant, o=offset), client)
            page = parse_smartrecruiters(data, tenant)
            jobs.extend(page)
            offset += 100
            if offset >= int(data.get("totalFound", 0)) or not page:
                break
        return jobs, None, offset >= int(data.get("totalFound", 0))
    data, new_etag, not_modified = fetch_json(URLS[provider].format(t=tenant), client, etag)
    if not_modified:
        return None, new_etag, True
    return PARSERS[provider](data, tenant), new_etag, True
