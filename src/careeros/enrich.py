"""Waterfall contact enrichment and email verification.

Providers run in order and every step is recorded (provider, outcome, cost). Nothing here probes mail servers
(no SMTP RCPT), scrapes login-walled sites, or claims a guessed address is real: 'confirmed' means the address was
found verbatim on a public page of the company's own domain, supplied by the user, or already stored as confirmed.
"""
from __future__ import annotations

import json
import re
import sqlite3
import unicodedata
from typing import Callable

import httpx

from .db import Database
from .discovery.careers import CareerPageError, _fetch_page
from .security import Vault
from .util import domain_of, now_iso

EMAIL_RE = re.compile(r"^[A-Za-z0-9.!#$%&'*+/=?^_`{|}~-]+@[A-Za-z0-9](?:[A-Za-z0-9-]{0,61}[A-Za-z0-9])?"
                      r"(?:\.[A-Za-z0-9](?:[A-Za-z0-9-]{0,61}[A-Za-z0-9])?)+$")
FIND_RE = re.compile(r"[A-Za-z0-9._%+-]{1,64}@[A-Za-z0-9.-]{1,253}\.[A-Za-z]{2,24}")
DOMAIN_RE = re.compile(r"^(?=.{4,253}$)([a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z]{2,24}$")
ROLE_LOCALS = {"admin", "administrator", "info", "contact", "support", "sales", "hello", "help", "office", "billing",
               "hr", "jobs", "careers", "recruiting", "recruitment", "press", "media", "marketing", "team", "mail",
               "webmaster", "postmaster", "abuse", "noreply", "no-reply", "donotreply", "enquiries", "inquiries",
               "privacy", "legal", "security", "accounts", "service", "feedback"}
DISPOSABLE = {"mailinator.com", "guerrillamail.com", "10minutemail.com", "tempmail.com", "temp-mail.org",
              "yopmail.com", "trashmail.com", "sharklasers.com", "getnada.com", "throwawaymail.com", "dispostable.com",
              "maildrop.cc", "fakeinbox.com", "mintemail.com", "mailnesia.com", "tempail.com", "emailondeck.com"}
ATS_HOSTS = ("greenhouse.io", "lever.co", "ashbyhq.com", "workable.com", "smartrecruiters.com", "myworkdayjobs.com",
             "linkedin.com", "indeed.com", "adzuna.com", "himalayas.app", "startup.jobs", "workatastartup.com")
PAGE_PATHS = ("/contact", "/contact-us", "/about", "/careers", "/team")
MAX_PAGES = 4
HTTP_TIMEOUT = 8.0
DOH_URL = "https://cloudflare-dns.com/dns-query"
APOLLO_URL = "https://api.apollo.io/api/v1/people/match"
APOLLO_VAULT_NAME = "api:apollo_api_key"  # same convention as API_CONNECTIONS in api/app.py
# Request shape (POST /people/match, x-api-key header, query parameters) and the response's person.email /
# person.email_status / person.organization fields were checked against docs.apollo.io on 2026-12-23.
# Not exercised against the live API: the code is only tested with a mocked transport.
APOLLO_REQUEST_VERIFIED_AGAINST_DOCS = True
APOLLO_LIVE_TESTED = False

Resolver = Callable[[str], "list[str] | None"]  # MX hosts; [] = domain has no mail route; None = lookup failed
Fetcher = Callable[[str], str]  # url -> html (must be SSRF-safe)
ApolloCaller = Callable[[dict, str], dict]


# ---------- verification ----------

def resolve_mx(domain: str) -> list[str] | None:
    """MX hosts via dnspython when installed, otherwise DNS-over-HTTPS. None means the lookup itself failed."""
    try:
        import dns.exception
        import dns.resolver
    except ImportError:
        dns = None
    if dns is not None:
        try:
            answers = dns.resolver.resolve(domain, "MX", lifetime=4.0)
            hosts = [str(r.exchange).rstrip(".") for r in answers]
            return [h for h in hosts if h]
        except (dns.resolver.NXDOMAIN, dns.resolver.NoAnswer):
            return []
        except Exception:
            return None
    try:
        resp = httpx.get(DOH_URL, params={"name": domain, "type": "MX"}, headers={"Accept": "application/dns-json"},
                         timeout=4.0)
        data = resp.json()
    except (httpx.HTTPError, ValueError):
        return None
    if data.get("Status") == 3:
        return []
    if data.get("Status") != 0:
        return None
    hosts = []
    for rec in data.get("Answer") or []:
        if rec.get("type") == 15:
            host = str(rec.get("data", "")).split(" ", 1)[-1].strip().rstrip(".")
            if host:
                hosts.append(host)
    return hosts


def verify_email(email: str, resolver: Resolver | None = None, guessed: bool = False, confirmed: bool = False) -> dict:
    """Syntax + disposable/role flags + MX lookup. Never contacts the mailbox.

    status: invalid | none (could not check) | pattern (guessed, MX ok) | mx_ok | confirmed (caller vouches for it).
    """
    email = (email or "").strip().lower()
    out = {"email": email, "status": "invalid", "syntax_ok": False, "disposable": False, "role": False, "mx": [],
           "reason": ""}
    if not email or len(email) > 254 or not EMAIL_RE.match(email) or ".." in email:
        out["reason"] = "not a valid email address"
        return out
    local, domain = email.rsplit("@", 1)
    if len(local) > 64:
        out["reason"] = "local part too long"
        return out
    out["syntax_ok"] = True
    out["disposable"] = domain in DISPOSABLE
    out["role"] = local.split("+", 1)[0] in ROLE_LOCALS
    mx = (resolver or resolve_mx)(domain)
    if mx is None:
        out["status"], out["reason"] = ("confirmed" if confirmed else "none"), "MX lookup failed; deliverability unknown"
        return out
    out["mx"] = mx[:5]
    if not mx:
        out["status"], out["reason"] = "invalid", "the domain has no mail server (MX)"
    elif out["disposable"]:
        out["status"], out["reason"] = "invalid", "disposable email domain"
    elif confirmed:
        out["status"], out["reason"] = "confirmed", "provided or found on a public page"
    elif guessed:
        out["status"], out["reason"] = "pattern", "guessed from a common pattern; the mailbox is unverified"
    else:
        out["status"], out["reason"] = "mx_ok", "domain accepts mail; the mailbox itself is unverified"
    return out


# ---------- helpers ----------

def clean_domain(value: str) -> str:
    value = (value or "").strip().lower()
    if "@" in value:
        value = value.rsplit("@", 1)[1]
    if "//" in value or "/" in value:
        value = domain_of(value if "//" in value else "https://" + value)
    value = value.removeprefix("www.").strip(".")
    return value if DOMAIN_RE.match(value) else ""


def _ascii(value: str) -> str:
    return re.sub(r"[^a-z]", "", unicodedata.normalize("NFKD", value).encode("ascii", "ignore").decode().lower())


def split_name(name: str) -> tuple[str, str]:
    parts = [p for p in re.split(r"[\s,]+", re.sub(r"\(.*?\)", " ", name or "")) if _ascii(p)]
    if not parts:
        return "", ""
    return _ascii(parts[0]), _ascii(parts[-1]) if len(parts) > 1 else ""


def pattern_candidates(name: str, domain: str) -> list[str]:
    first, last = split_name(name)
    if not first or not domain:
        return []
    if not last:
        return [f"{first}@{domain}"]
    locals_ = [f"{first}.{last}", f"{first}{last}", f"{first[0]}{last}", f"{first}", f"{first[0]}.{last}",
               f"{first}{last[0]}", f"{first}_{last}", f"{last}.{first}", f"{last}"]
    return [f"{p}@{domain}" for p in dict.fromkeys(locals_)]


def _on_domain(email: str, domain: str) -> bool:
    host = email.rsplit("@", 1)[-1].lower()
    return host == domain or host.endswith("." + domain)


def extract_emails(html: str, domain: str) -> list[str]:
    """mailto: links and visible addresses that belong to the company's own domain."""
    found: dict[str, None] = {}
    text = re.sub(r"<[^>]+>", " ", html)
    for raw in re.findall(r"mailto:([^\"'?<>\s]+)", html, re.I) + FIND_RE.findall(html) + FIND_RE.findall(text):
        addr = raw.strip().strip(".,;:()<>").lower().replace("%40", "@")
        if EMAIL_RE.match(addr) and _on_domain(addr, domain):
            found[addr] = None
    return list(found)[:25]


def _matches_person(email: str, name: str) -> bool:
    first, last = split_name(name)
    local = _ascii(email.split("@", 1)[0])
    if not first:
        return False
    if last and (last in local and len(last) >= 3 or local.startswith(first[0] + last)):
        return True
    return bool(not last and local == first)


def _default_fetch() -> Fetcher:
    client = httpx.Client(timeout=HTTP_TIMEOUT, follow_redirects=False)

    def fetch(url: str) -> str:
        return _fetch_page(url, client)[1]
    return fetch


def _step(steps: list, provider: str, outcome: str, detail: str = "", **extra) -> None:
    steps.append({"provider": provider, "outcome": outcome, "cost": 0, "detail": detail[:300], **extra})


def _site_domain(url: str) -> str:
    host = domain_of(url)
    return "" if not host or any(host == h or host.endswith("." + h) for h in ATS_HOSTS) else host


# ---------- providers ----------

def provider_local(db: Database, name: str, company: str, domain: str, exclude_id: int | None = None) -> dict:
    """Existing contacts and jobs. Returns {email,status,source,domain,company_emails,company}."""
    out: dict = {"email": "", "status": "none", "source": "", "domain": domain, "company_emails": [], "company": company}
    if not domain and company:
        for job in db.query("SELECT url, apply_url FROM jobs WHERE lower(company)=lower(?) ORDER BY id DESC LIMIT 20",
                            (company,)):
            domain = _site_domain(job["apply_url"]) or _site_domain(job["url"])
            if domain:
                out["domain"] = domain
                break
        if not domain:
            row = db.one("SELECT company_domain FROM contacts WHERE owner_id=current_owner() AND lower(company)=lower(?) AND company_domain<>'' LIMIT 1",
                         (company,))
            out["domain"] = domain = (row or {}).get("company_domain", "")
    if not domain:
        return out
    first, last = split_name(name)
    for c in db.query("SELECT id, name, email, email_status, email_source FROM contacts WHERE owner_id=current_owner() AND company_domain=? AND email<>''",
                      (domain,)):
        if c["id"] == exclude_id:
            continue
        if split_name(c["name"]) == (first, last) and first and c["email_status"] != "invalid":
            out.update(email=c["email"], status=c["email_status"] if c["email_status"] in ("confirmed", "mx_ok", "pattern")
                       else "mx_ok", source="local:contact")
            return out
    emails: dict[str, None] = {}
    for job in db.query("SELECT apply_url, description FROM jobs WHERE lower(company)=lower(?) OR url LIKE ? LIMIT 30",
                        (company or "\0", f"%{domain}%")):
        blob = f"{job['apply_url']} {job['description']}"
        for addr in extract_emails(blob, domain):
            emails[addr] = None
    out["company_emails"] = list(emails)[:10]
    for addr in out["company_emails"]:
        if _matches_person(addr, name):
            out.update(email=addr, status="confirmed", source="local:job")
            break
    return out


def provider_pages(domain: str, name: str, fetch: Fetcher, steps: list) -> dict:
    """Public company pages only (home/contact/about/careers/team); stays on the company's own domain."""
    out = {"email": "", "company_emails": [], "pages": [], "title": ""}
    seen: dict[str, None] = {}
    for path in ("/",) + PAGE_PATHS[:MAX_PAGES - 1]:
        url = f"https://{domain}{path}"
        try:
            html = fetch(url)
        except (CareerPageError, httpx.HTTPError, ValueError) as exc:
            _step(steps, "public_pages", "skipped", f"{url}: {str(exc)[:120]}")
            continue
        out["pages"].append(url)
        if not out["title"]:
            m = re.search(r"<title[^>]*>(.*?)</title>", html, re.I | re.S)
            out["title"] = re.sub(r"\s+", " ", m.group(1)).strip()[:150] if m else ""
        for addr in extract_emails(html, domain):
            seen[addr] = None
    out["company_emails"] = list(seen)[:15]
    for addr in out["company_emails"]:
        if name and _matches_person(addr, name):
            out["email"] = addr
            break
    return out


def apollo_configured(vault: Vault) -> bool:
    return bool(vault.get(APOLLO_VAULT_NAME))


def _apollo_http(params: dict, key: str) -> dict:
    resp = httpx.post(APOLLO_URL, params=params, headers={"x-api-key": key, "Accept": "application/json",
                                                         "Cache-Control": "no-cache"}, timeout=12.0)
    if resp.status_code in (401, 403):
        raise ValueError("Apollo rejected the API key")
    if resp.status_code == 429:
        raise ValueError("Apollo rate limit reached")
    resp.raise_for_status()
    return resp.json()


def provider_apollo(name: str, domain: str, company: str, key: str, call: ApolloCaller | None = None) -> dict:
    params = {"name": name, "domain": domain}
    if company:
        params["organization_name"] = company
    data = (call or _apollo_http)(params, key)
    person = data.get("person") or {}
    email = str(person.get("email") or "").strip().lower()
    if "email_not_unlocked" in email or not EMAIL_RE.match(email):
        email = ""
    org = person.get("organization") or {}
    return {"email": email, "apollo_status": str(person.get("email_status") or ""), "title": person.get("title") or "",
            "company": {"name": org.get("name") or "", "website": org.get("website_url") or "",
                        "industry": org.get("industry") or ""}}


# ---------- waterfall ----------

def find_email(db: Database, vault: Vault | None, name: str, domain: str = "", company: str = "",
               resolver: Resolver | None = None, fetch: Fetcher | None = None, apollo: ApolloCaller | None = None,
               exclude_id: int | None = None) -> dict:
    """Run the providers in order. Returns {email,status,source,candidates,company,steps}. Writes nothing."""
    steps: list[dict] = []
    domain = clean_domain(domain)
    result: dict = {"email": "", "status": "none", "source": "", "candidates": [], "company": {"name": company,
                    "domain": domain}, "steps": steps}

    def finish(email: str, status: str, source: str) -> dict:
        result.update(email=email, status=status, source=source)
        return result

    # (a) local data
    local = provider_local(db, name, company, domain, exclude_id)
    domain = domain or local["domain"]
    result["company"]["domain"] = domain
    if local["company_emails"]:
        result["company"]["emails"] = local["company_emails"]
    if local["email"]:
        _step(steps, "local", "found", f"matched via {local['source']}")
        result["candidates"].append({"email": local["email"], "status": local["status"], "source": local["source"]})
        return finish(local["email"], local["status"], local["source"])
    _step(steps, "local", "miss", "no matching contact or job data" if domain else "no company domain known")
    if not domain:
        _step(steps, "public_pages", "skipped", "no company domain")
        _step(steps, "pattern", "skipped", "no company domain")
        return result

    # (b) public company pages
    fetch = fetch or _default_fetch()
    pages = provider_pages(domain, name, fetch, steps)
    if pages["title"]:
        result["company"]["title"] = pages["title"]
    if pages["company_emails"]:
        result["company"]["emails"] = list(dict.fromkeys(result["company"].get("emails", []) + pages["company_emails"]))
    if pages["email"]:
        res = verify_email(pages["email"], resolver, confirmed=True)
        _step(steps, "public_pages", "found", f"found on {len(pages['pages'])} public page(s)")
        result["candidates"].append({"email": pages["email"], "status": "confirmed", "source": "public_page"})
        return finish(pages["email"], "confirmed" if res["status"] != "invalid" else "invalid", "public_page")
    _step(steps, "public_pages", "miss", f"{len(pages['pages'])} page(s) read, "
          f"{len(pages['company_emails'])} company address(es), none matching the person")

    # (c) pattern generation + MX verification
    best = None
    cands = pattern_candidates(name, domain)
    if not cands:
        _step(steps, "pattern", "skipped", "need at least a first name")
    else:
        checks = [verify_email(c, resolver, guessed=True) for c in cands[:6]]
        usable = [c for c in checks if c["status"] == "pattern"]
        result["candidates"].extend({"email": c["email"], "status": c["status"], "source": "pattern"} for c in checks)
        if usable:
            best = usable[0]["email"]
            _step(steps, "pattern", "guess", "domain accepts mail; pattern guess is unverified")
        else:
            _step(steps, "pattern", "miss", checks[0]["reason"] if checks else "no candidates")

    # (d) optional Apollo
    key = vault.get(APOLLO_VAULT_NAME) if vault else None
    if key:
        try:
            got = provider_apollo(name, domain, company, key, apollo)
        except (ValueError, httpx.HTTPError) as exc:
            _step(steps, "apollo", "error", str(exc)[:200])
        else:
            if got["company"]["name"]:
                result["company"]["apollo"] = got["company"]
            if got["email"]:
                res = verify_email(got["email"], resolver)
                _step(steps, "apollo", "found", "email returned by Apollo (may consume Apollo credits)")
                if res["status"] != "invalid":
                    result["candidates"].insert(0, {"email": got["email"], "status": res["status"], "source": "apollo"})
                    return finish(got["email"], res["status"], "apollo")
            else:
                _step(steps, "apollo", "miss", "no email returned")
    else:
        _step(steps, "apollo", "skipped", "no Apollo API key configured")
    if best:
        return finish(best, "pattern", "pattern")
    return result


def waterfall_contact(db: Database, vault: Vault | None, contact_id: int, actor: str = "system", **kw) -> dict:
    contact = db.one("SELECT * FROM contacts WHERE id=? AND owner_id=current_owner()", (contact_id,))
    if not contact:
        raise LookupError("contact not found")
    if contact["email"] and contact["email_status"] == "confirmed":
        res = {"email": contact["email"], "status": "confirmed", "source": contact["email_source"], "candidates": [],
               "company": {"domain": contact["company_domain"]},
               "steps": [{"provider": "existing", "outcome": "kept", "cost": 0,
                          "detail": "the contact already has a confirmed email"}]}
    else:
        res = find_email(db, vault, contact["name"], contact["company_domain"], contact["company"],
                         exclude_id=contact_id, **kw)
    applied = False
    if res["email"] and res["status"] in ("confirmed", "mx_ok", "pattern") and res["email"] != contact["email"] \
            and contact["email_status"] != "confirmed":
        try:
            db.execute("UPDATE contacts SET email=?, email_status=?, email_source=?, "
                       "company_domain=CASE WHEN company_domain='' THEN ? ELSE company_domain END, updated_at=? "
                       "WHERE id=? AND owner_id=current_owner()", (res["email"], res["status"], res["source"], res["company"].get("domain", ""),
                                      now_iso(), contact_id))
            applied = True
        except sqlite3.IntegrityError:
            _step(res["steps"], "store", "skipped", "another contact already uses this email")
    run_id = db.execute("INSERT INTO enrichment_runs (contact_id, subject, steps, result, created_at) VALUES (?,?,?,?,?)",
                        (contact_id, contact["name"][:200], json.dumps(res["steps"]),
                         json.dumps({k: res[k] for k in ("email", "status", "source", "company", "candidates")}),
                         now_iso()))
    db.audit(actor, "contact.enrich", "contact", contact_id, json.dumps({"status": res["status"], "source": res["source"],
                                                                            "applied": applied, "run_id": run_id}))
    return {"run_id": run_id, "contact_id": contact_id, "applied": applied, **res}
