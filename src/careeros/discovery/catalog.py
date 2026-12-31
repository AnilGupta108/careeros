from __future__ import annotations

import csv
import io
import os
import shutil

import httpx

from ..db import Database
from ..util import now_iso
from .adapters import TENANT_RE, URLS, USER_AGENT, SEARCH_PROVIDERS

# Open directory of public company job boards (CC BY 4.0, storesignalhq/ats-job-boards). Credit it wherever it is shown.
CATALOG_URL = "https://raw.githubusercontent.com/storesignalhq/ats-job-boards/main/boards.csv"
ATTRIBUTION = "Board list: storesignalhq/ats-job-boards (CC BY 4.0)"
MAX_CATALOG_BYTES = 8 * 1024 * 1024
MAX_IMPORT = 20000
DEFAULT_DB_CAP_MB = 400  # protects the small Railway volume; override with CAREEROS_MAX_DB_MB
VOLUME_SHARE = 0.55
FREE_SHARE = 0.15  # keep this share of the volume free
MIN_FREE_BYTES = 64 * 1024 * 1024


class CatalogError(Exception):
    pass


def _volume(db_path) -> tuple[int, int] | None:
    try:
        usage = shutil.disk_usage(os.path.dirname(os.path.abspath(db_path)) or ".")
        return usage.total, usage.free
    except OSError:
        return None


def db_cap_bytes(db_path=None) -> int:
    """CAREEROS_MAX_DB_MB if set; otherwise 400 MB, lowered to 55% of a small volume (room for the WAL and migrations)."""
    raw = os.environ.get("CAREEROS_MAX_DB_MB")
    if raw:
        try:
            return max(50, int(raw)) * 1024 * 1024
        except ValueError:
            pass
    cap = DEFAULT_DB_CAP_MB * 1024 * 1024
    volume = _volume(db_path) if db_path is not None else None
    if volume:
        cap = min(cap, max(50 * 1024 * 1024, int(volume[0] * VOLUME_SHARE)))
    return cap


def db_bytes(db: Database) -> int:
    total = 0
    for suffix in ("", "-wal", "-shm"):
        try:
            total += os.path.getsize(f"{db.path}{suffix}")
        except OSError:
            pass
    return total


def db_full(db: Database) -> bool:
    if db_bytes(db) >= db_cap_bytes(db.path):
        return True
    volume = _volume(db.path)
    return bool(volume) and volume[1] < max(MIN_FREE_BYTES, int(volume[0] * FREE_SHARE))


def fetch_catalog(client: httpx.Client | None = None) -> str:
    client = client or httpx.Client(timeout=60, follow_redirects=True, headers={"User-Agent": USER_AGENT})
    try:
        response = client.get(CATALOG_URL)
    except httpx.HTTPError as exc:
        raise CatalogError(f"could not download the board list: {exc.__class__.__name__}") from exc
    if response.status_code != 200:
        raise CatalogError(f"board list returned HTTP {response.status_code}")
    if len(response.content) > MAX_CATALOG_BYTES:
        raise CatalogError("board list is larger than expected")
    return response.text


def parse_catalog(text: str, providers: set[str]) -> list[dict]:
    """Supported ATS rows only, biggest boards first. Search aggregators are never taken from the directory."""
    rows = []
    for row in csv.DictReader(io.StringIO(text)):
        ats, slug = (row.get("ats") or "").strip().lower(), (row.get("slug") or "").strip()
        if ats not in providers or ats in SEARCH_PROVIDERS or not TENANT_RE.match(slug):
            continue
        try:
            size = int(row.get("open_jobs") or 0)
        except ValueError:
            size = 0
        rows.append({"provider": ats, "tenant": slug, "company": (row.get("company_name") or "").strip()[:200], "open_jobs": size})
    rows.sort(key=lambda r: r["open_jobs"], reverse=True)
    return rows


def import_catalog(db: Database, limit: int, providers: list[str] | None, actor: str,
                   client: httpx.Client | None = None) -> dict:
    wanted = {p for p in (providers or sorted(URLS)) if p in URLS and p not in SEARCH_PROVIDERS}
    if not wanted:
        raise CatalogError("choose at least one supported ATS provider")
    limit = max(1, min(int(limit), MAX_IMPORT))
    rows = parse_catalog(fetch_catalog(client), wanted)
    added = existing = 0
    now = now_iso()
    with db.tx() as conn:
        for row in rows:
            if added >= limit:
                break
            cur = conn.execute("INSERT OR IGNORE INTO job_sources (provider, tenant, company, created_at) VALUES (?,?,?,?)",
                               (row["provider"], row["tenant"], row["company"], now))
            if cur.rowcount:
                added += 1
            else:
                existing += 1
        db.audit(actor, "source.import_catalog", "source", "", f'{{"added": {added}, "limit": {limit}}}', conn=conn)
    return {"added": added, "already_present": existing, "available": len(rows), "attribution": ATTRIBUTION}
