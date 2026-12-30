from __future__ import annotations

import ipaddress
import json
import re
import socket
from urllib.parse import urljoin, urlparse

import httpx

from .adapters import URLS, USER_AGENT, FetchError, detect_provider, fetch_json

MAX_PAGE_BYTES = 2 * 1024 * 1024
MAX_REDIRECTS = 3
LINK_RE = re.compile(r"""(?:https?:)?//[^\s"'<>]+""", re.I)
SECOND_LEVEL = {"co", "com", "org", "net", "ac", "gov", "edu"}
# Official public job-board APIs probed by company name when a careers page has no ATS links (e.g. JavaScript-rendered).
PROBES = {
    "greenhouse": "https://boards-api.greenhouse.io/v1/boards/{t}/jobs",
    "lever": "https://api.lever.co/v0/postings/{t}?mode=json&limit=5",
    "ashby": "https://api.ashbyhq.com/posting-api/job-board/{t}",
}


class CareerPageError(ValueError):
    pass


def _public_host(host: str) -> bool:
    try:
        infos = socket.getaddrinfo(host, None)
    except socket.gaierror:
        return False
    for info in infos:
        address = ipaddress.ip_address(info[4][0].split("%", 1)[0])
        if not address.is_global or address.is_multicast:
            return False
    return bool(infos)


def _check_url(url: str) -> str:
    parsed = urlparse(url)
    if parsed.scheme not in ("http", "https") or not parsed.hostname:
        raise CareerPageError("only http(s) careers page URLs are supported")
    if parsed.username or parsed.password:
        raise CareerPageError("URLs with embedded credentials are not allowed")
    if parsed.port not in (None, 80, 443):
        raise CareerPageError("only standard web ports are allowed")
    try:
        ipaddress.ip_address(parsed.hostname)
        literal = True
    except ValueError:
        literal = False
    if (literal and not ipaddress.ip_address(parsed.hostname).is_global) or not _public_host(parsed.hostname):
        raise CareerPageError("this address is not allowed: careers pages must be on the public internet")
    return url


def _fetch_page(url: str, client: httpx.Client) -> tuple[str, str]:
    for _ in range(MAX_REDIRECTS + 1):
        _check_url(url)
        try:
            with client.stream("GET", url, headers={"User-Agent": USER_AGENT, "Accept": "text/html"}) as resp:
                if resp.is_redirect:
                    location = resp.headers.get("location")
                    if not location:
                        raise CareerPageError("redirect without a location")
                    url = urljoin(url, location)
                    continue
                if resp.status_code in (403, 429):
                    raise CareerPageError(f"the site blocked or rate-limited the request (HTTP {resp.status_code})")
                if resp.status_code != 200:
                    raise CareerPageError(f"the careers page returned HTTP {resp.status_code}")
                body = bytearray()
                for chunk in resp.iter_bytes():
                    body.extend(chunk)
                    if len(body) > MAX_PAGE_BYTES:
                        break
                return url, bytes(body[:MAX_PAGE_BYTES]).decode(resp.encoding or "utf-8", errors="replace")
        except httpx.HTTPError as exc:
            raise CareerPageError(f"could not load the careers page ({exc.__class__.__name__})") from exc
    raise CareerPageError("too many redirects")


def find_ats_sources(url: str, client: httpx.Client | None = None) -> list[dict]:
    """Find supported ATS job boards for a company: directly from an ATS URL, or by scanning its careers page.

    Only the page itself is fetched; linked pages are not crawled. Returns de-duplicated {provider, tenant, evidence}.
    """
    url = url.strip()
    direct = detect_provider(url)
    if direct and direct[0] in URLS:
        return [{"provider": direct[0], "tenant": direct[1], "evidence": url, "confirmed": True}]
    own = client is None
    client = client or httpx.Client(timeout=15, follow_redirects=False)
    try:
        final_url, html = _fetch_page(url, client)
    finally:
        if own:
            client.close()
    found: dict[tuple[str, str], dict] = {}
    for match in LINK_RE.finditer(html.replace("&amp;", "&")):
        link = urljoin(final_url, match.group(0))
        hit = detect_provider(link)
        if hit and hit[0] in URLS and hit not in found:
            found[hit] = {"provider": hit[0], "tenant": hit[1], "evidence": link[:500], "confirmed": True}
    return list(found.values()) or probe_by_name(final_url)


def _registrable(host: str) -> list[str]:
    labels = host.lower().rstrip(".").split(".")
    keep = 3 if len(labels) >= 3 and labels[-2] in SECOND_LEVEL and len(labels[-1]) == 2 else 2
    return labels[-keep:]


def company_slug(url: str) -> str:
    return _registrable(urlparse(url).hostname or "")[0]


def probe_by_name(url: str) -> list[dict]:
    host = urlparse(url).hostname or ""
    return probe_slug(company_slug(url), domain=".".join(_registrable(host)))


def probe_slug(slug: str, domain: str = "", company: str = "") -> list[dict]:
    """Try the official Greenhouse/Lever/Ashby APIs for a company slug.

    A match is `confirmed` only when a posting links back to the company's own domain or names the company;
    otherwise it is returned unconfirmed so the user can check it is the right employer.
    """
    want = re.sub(r"[^a-z0-9]", "", (company or slug).lower())
    if not slug or not re.fullmatch(r"[a-z0-9][a-z0-9-]{1,60}", slug):
        return []
    found = []
    for provider, template in PROBES.items():
        api = template.format(t=slug)
        try:
            data, _, _ = fetch_json(api)
        except FetchError:
            continue
        jobs = data.get("jobs", []) if isinstance(data, dict) else data if isinstance(data, list) else []
        if not jobs:
            continue
        confirmed = False
        for job in jobs[:50]:
            link = job.get("absolute_url") or job.get("hostedUrl") or job.get("jobUrl") or ""
            job_host = (urlparse(link).hostname or "").lower()
            posted_by = re.sub(r"[^a-z0-9]", "", str(job.get("company_name") or "").lower())
            if (domain and (job_host == domain or job_host.endswith("." + domain))) or (posted_by and posted_by == want):
                confirmed = True
                break
        found.append({"provider": provider, "tenant": slug, "evidence": api, "confirmed": confirmed})
    return found


def register_sources(db, found: list[dict], company: str = "", actor: str = "worker", note: str = "") -> list[int]:
    """Add found boards as sources (idempotent) and queue a one-time discovery for each new one."""
    from ..util import now_iso
    from ..worker import enqueue

    new_ids = []
    with db.tx() as conn:
        for item in found:
            cur = conn.execute("INSERT OR IGNORE INTO job_sources (provider, tenant, company, created_at) VALUES (?,?,?,?)",
                               (item["provider"], item["tenant"], company[:200], now_iso()))
            if cur.rowcount:
                new_ids.append(cur.lastrowid)
        db.audit(actor, "source.discover", "source", "", json.dumps({"from": note[:500], "found": found}), conn)
    for sid in new_ids:
        enqueue(db, "discover", {"source_id": sid}, idem_key=f"discover-new:{sid}")
    return new_ids


def scan_into_sources(db, url: str, company: str = "", actor: str = "worker") -> dict:
    """Scan a careers page and register any supported job boards as sources (idempotent per provider/tenant)."""
    found = find_ats_sources(url)
    new_ids = register_sources(db, found, company, actor, url)
    return {"url": url, "found": [{"provider": f["provider"], "tenant": f["tenant"]} for f in found],
            "discovery_queued": len(new_ids)}
