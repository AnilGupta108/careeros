from __future__ import annotations

import json
import re

from .autopilot import get_cfg
from .db import Database
from .discovery import adapters
from .discovery.adapters import SEARCH_PROVIDERS, valid_tenant
from .discovery.careers import probe_slug, register_sources, scan_into_sources
from .matching import get_prefs
from .worker import enqueue
from . import tenancy

MAX_COMPANIES = 100
CURRENCIES = {"INR", "USD", "EUR", "GBP", "CAD", "AUD", "SGD", "AED", "JPY", "CHF"}
COUNTRY_CODES = {"india": "in", "united kingdom": "gb", "uk": "gb", "england": "gb", "united states": "us", "usa": "us",
                 "us": "us", "canada": "ca", "australia": "au", "germany": "de", "france": "fr", "netherlands": "nl",
                 "singapore": "sg", "new zealand": "nz", "south africa": "za", "brazil": "br", "mexico": "mx",
                 "poland": "pl", "switzerland": "ch", "italy": "it", "spain": "es", "austria": "at", "belgium": "be"}


def slug_candidates(name: str) -> list[str]:
    base = re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-")
    out = []
    for slug in (base.replace("-", ""), base):
        if slug and slug not in out and re.fullmatch(r"[a-z0-9][a-z0-9-]{1,60}", slug):
            out.append(slug)
    return out


def scan_company(db: Database, name: str) -> dict:
    """Find a company's job boards from its name (or careers URL) via official public ATS APIs."""
    name = name.strip()
    if name.lower().startswith(("http://", "https://")):
        return scan_into_sources(db, name)
    for slug in slug_candidates(name):
        found = probe_slug(slug, company=name)
        if found:
            register_sources(db, found, name, "worker", f"company name: {name}")
            return {"company": name, "found": found}
    return {"company": name, "found": [], "note": "no Greenhouse/Lever/Ashby board found under this name"}


def _save(db: Database, key: str, value: dict, actor: str) -> None:
    tenancy.put_setting(db, key, value, actor)


ROLE_WORDS = {"developer", "engineer", "senior", "junior", "sr", "jr", "lead", "staff", "principal", "intern",
              "specialist", "associate", "manager", "consultant", "analyst", "programmer", "architect", "expert"}


def _search_tenant(role: str, place: str = "", provider: str = "") -> str:
    keyword = re.sub(r"[^A-Za-z0-9 .+#_-]", " ", role).strip()[:60]
    if provider == "jobicy":
        # Jobicy's tag filter matches skill tags ("python", "generative ai"), not job titles ("Python Developer").
        keyword = " ".join(w for w in keyword.split() if w.lower() not in ROLE_WORDS) or keyword
    return f"{keyword}@{place}" if place else keyword


def start_hunt(db: Database, body: dict, actor: str) -> dict:
    """Turn 'companies + role + location + experience + salary' into preferences, sources, and background work.

    Everything stops at the approval inbox: nothing is approved, submitted, or sent.
    """
    companies = list({c.strip().lower(): c.strip() for c in re.split(r"[\n,;]+", str(body.get("companies") or ""))
                      if c.strip()}.values())[:MAX_COMPANIES]
    role = str(body.get("role") or "").strip()[:80]
    location = re.sub(r"[^A-Za-z .-]", "", str(body.get("location") or "")).strip()[:40]
    if not companies and not role:
        raise ValueError("enter at least one company or a role to search for")
    currency = str(body.get("salary_currency") or "INR").upper()
    if currency not in CURRENCIES:
        raise ValueError(f"currency must be one of {sorted(CURRENCIES)}")
    salary = body.get("salary_min")
    experience = body.get("experience_years")
    try:
        salary = float(salary) if salary not in (None, "") else None
        experience = float(experience) if experience not in (None, "") else None
    except (TypeError, ValueError):
        raise ValueError("salary and experience must be numbers")
    if (salary is not None and salary < 0) or (experience is not None and not 0 <= experience <= 60):
        raise ValueError("salary and experience must be realistic positive numbers")

    prefs = get_prefs(db)
    if role and role.lower() not in [t.lower() for t in prefs.get("target_titles", [])]:
        prefs["target_titles"] = [*prefs.get("target_titles", []), role]
    mode = str(body.get("location_mode") or "").lower()
    if mode == "anywhere":
        prefs["locations"] = []  # an explicit "Anywhere" clears earlier place constraints
    elif mode == "replace" and location:
        prefs["locations"] = [location]
    elif location and location.lower() not in [l.lower() for l in prefs.get("locations", [])]:
        prefs["locations"] = [*prefs.get("locations", []), location]
    if isinstance(body.get("remote_ok"), bool):
        prefs["remote_ok"] = body["remote_ok"]
    if salary is not None:
        prefs["salary_floor"], prefs["salary_currency"] = salary, currency
    if experience is not None:
        prefs["experience_years"] = experience
    _save(db, "matching.prefs", prefs, actor)
    _save(db, "autopilot.config", {**get_cfg(db), "auto_prepare": True}, actor)

    searches = []
    if role:
        for provider, place in (("himalayas", location), ("jobicy", location.lower()), ("remotive", ""),
                                ("remoteok", location)):
            tenant = _search_tenant(role, place, provider)
            if valid_tenant(provider, tenant) and provider in SEARCH_PROVIDERS:
                searches.append({"provider": provider, "tenant": tenant, "confirmed": True})
        country = COUNTRY_CODES.get(location.lower())
        if country and adapters._credential("api:adzuna_app_id") and adapters._credential("api:adzuna_app_key"):
            tenant = _search_tenant(role, country)
            if valid_tenant("adzuna", tenant):
                searches.append({"provider": "adzuna", "tenant": tenant, "confirmed": True})
        if adapters._credential("api:startupjobs_api_key") and (not location or country):
            tenant = _search_tenant(role, country or "")
            if valid_tenant("startupjobs", tenant):
                searches.append({"provider": "startupjobs", "tenant": tenant, "confirmed": True})
        register_sources(db, searches, "", actor, f"job hunt role: {role}")
    for name in companies:
        enqueue(db, "scan_company", {"name": name[:200]}, idem_key=f"scan-company:{name.lower()[:200]}", max_attempts=1)
    enqueue(db, "rescore", {})
    db.audit(actor, "hunt.start", "hunt", "", json.dumps({"companies": companies, "role": role, "location": location,
                                                          "experience_years": experience, "salary_min": salary,
                                                          "salary_currency": currency}))
    return {"companies_queued": len(companies), "searches": [f"{s['provider']}:{s['tenant']}" for s in searches],
            "prefs": {k: prefs.get(k) for k in ("target_titles", "locations", "salary_floor", "salary_currency",
                                                "experience_years")}}
