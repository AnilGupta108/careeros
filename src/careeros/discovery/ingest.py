from __future__ import annotations

import json
import os
import re
from datetime import datetime, timedelta, timezone

from ..db import Database
from ..util import now_iso
from .adapters import SEARCH_PROVIDERS, FetchError, fetch_source

CLOSE_AFTER_MISSED_SCANS = 3
RETENTION_DAYS = 30  # open/stale jobs not seen in a scan for this long are archived (status='closed'); never deleted
_COMPANY_SUFFIX = re.compile(r"\b(inc|llc|ltd|limited|corp|corporation|co|gmbh|plc|pvt|private|technologies|labs)\b\.?")
_NON_WORD = re.compile(r"[^a-z0-9]+")


def _norm(value: str | None) -> str:
    return " ".join(_NON_WORD.sub(" ", (value or "").lower()).split())


def dedupe_key(company: str | None, title: str | None, location: str | None) -> str:
    """Normalized company|title|location: the same posting syndicated by several boards collapses to one key."""
    company_key = _norm(_COMPANY_SUFFIX.sub(" ", (company or "").lower()))
    return f"{company_key}|{_norm(title)}|{_norm(location)}"[:400]


def _env_int(name: str, default: int) -> int:
    try:
        return max(0, int(os.environ.get(name, "") or default))
    except ValueError:
        return default


def ingest_limits() -> dict:
    """Raw-ingestion caps that protect the small hosted volume. 0 disables a cap."""
    from ..runtime import detect
    low = detect().low_resource
    return {"per_source_new": _env_int("CAREEROS_MAX_NEW_JOBS_PER_SOURCE", 300 if low else 2000),
            "max_open_jobs": _env_int("CAREEROS_MAX_OPEN_JOBS", 15000 if low else 0)}


def upsert_jobs(db: Database, source: dict, jobs: list[dict], complete: bool) -> dict:
    """Upsert normalized jobs. Disappearance only counts after complete scans: stale first, closed after repeated misses."""
    now = now_iso()
    stats = {"new": 0, "updated": 0, "unchanged": 0, "stale": 0, "closed": 0, "duplicates": 0, "capped": 0}
    seen = set()
    limits = ingest_limits()
    with db.tx() as conn:
        open_jobs = (conn.execute("SELECT COUNT(*) FROM jobs WHERE status!='closed'").fetchone()[0]
                     if limits["max_open_jobs"] else 0)
        for j in jobs:
            seen.add(j["external_id"])
            row = conn.execute("SELECT id, content_hash FROM jobs WHERE provider=? AND tenant=? AND external_id=?",
                               (j["provider"], j["tenant"], j["external_id"])).fetchone()
            key = dedupe_key(j["company"] or source.get("company", ""), j["title"], j["location"])
            if row is None:
                twin = key.split("|")[1] and conn.execute("SELECT id FROM jobs WHERE dedupe_key=? AND source_id IS NOT ? AND status!='closed' LIMIT 1",
                                    (key, source["id"])).fetchone()
                if twin:  # same posting already ingested from another board: keep one row, refresh it
                    conn.execute("UPDATE jobs SET last_seen_at=? WHERE id=?", (now, twin["id"]))
                    stats["duplicates"] += 1
                    continue
                if ((limits["per_source_new"] and stats["new"] >= limits["per_source_new"])
                        or (limits["max_open_jobs"] and open_jobs + stats["new"] >= limits["max_open_jobs"])):
                    stats["capped"] += 1
                    continue
            values = (j["title"], j["company"] or source.get("company", ""), j["location"],
                      None if j["remote"] is None else int(bool(j["remote"])), j["employment_type"], j["department"],
                      j["salary_min"], j["salary_max"], j["salary_currency"], j["url"], j["apply_url"],
                      j["description"], j["posted_at"], j["source_updated_at"], j["content_hash"],
                      json.dumps(j["injection_flags"]))
            if row is None:
                conn.execute(
                    "INSERT INTO jobs (title, company, location, remote, employment_type, department, salary_min, salary_max,"
                    " salary_currency, url, apply_url, description, posted_at, source_updated_at, content_hash, injection_flags,"
                    " source_id, provider, tenant, external_id, first_seen_at, last_seen_at, dedupe_key)"
                    " VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                    values + (source["id"], j["provider"], j["tenant"], j["external_id"], now, now, key))
                stats["new"] += 1
            elif row["content_hash"] != j["content_hash"]:
                conn.execute(
                    "UPDATE jobs SET title=?, company=?, location=?, remote=?, employment_type=?, department=?, salary_min=?,"
                    " salary_max=?, salary_currency=?, url=?, apply_url=?, description=?, posted_at=?, source_updated_at=?,"
                    " content_hash=?, injection_flags=?, status='open', missed_scans=0, last_seen_at=?, dedupe_key=? WHERE id=?",
                    values + (now, key, row["id"]))
                stats["updated"] += 1
            else:
                conn.execute("UPDATE jobs SET status='open', missed_scans=0, last_seen_at=? WHERE id=?", (now, row["id"]))
                stats["unchanged"] += 1
        if complete:
            for row in conn.execute("SELECT id, external_id, missed_scans FROM jobs WHERE source_id=? AND status!='closed'",
                                    (source["id"],)).fetchall():
                if row["external_id"] in seen:
                    continue
                missed = row["missed_scans"] + 1
                if missed >= CLOSE_AFTER_MISSED_SCANS:
                    conn.execute("UPDATE jobs SET status='closed', missed_scans=? WHERE id=?", (missed, row["id"]))
                    stats["closed"] += 1
                else:
                    conn.execute("UPDATE jobs SET status='stale', missed_scans=? WHERE id=?", (missed, row["id"]))
                    stats["stale"] += 1
    return stats


def archive_stale(db: Database, days: int | None = None) -> int:
    """Close jobs that no scan has seen for `days` (CAREEROS_JOB_RETENTION_DAYS, default 30). Rows are kept, not deleted."""
    days = days if days is not None else (_env_int("CAREEROS_JOB_RETENTION_DAYS", RETENTION_DAYS) or RETENTION_DAYS)
    cutoff = (datetime.now(timezone.utc) - timedelta(days=days)).strftime("%Y-%m-%dT%H:%M:%S")
    with db.tx() as conn:
        return conn.execute("UPDATE jobs SET status='closed' WHERE status!='closed' AND COALESCE(last_seen_at, first_seen_at) < ?",
                            (cutoff,)).rowcount


def backfill_dedupe_keys(db: Database, batch: int = 5000) -> int:
    rows = db.query("SELECT id, company, title, location FROM jobs WHERE dedupe_key IS NULL LIMIT ?", (batch,))
    if rows:
        with db.tx() as conn:
            conn.executemany("UPDATE jobs SET dedupe_key=? WHERE id=?",
                             [(dedupe_key(r["company"], r["title"], r["location"]), r["id"]) for r in rows])
    return len(rows)


def record_failure(db: Database, source_id: int, message: str) -> dict:
    """Exponential backoff per source (10 min, doubling); after CIRCUIT_THRESHOLD consecutive failures the circuit opens
    and the source is only retried once a day until a fetch succeeds."""
    from ..sync import CIRCUIT_COOLDOWN, CIRCUIT_THRESHOLD, ERROR_RETRY
    row = db.one("SELECT fail_count FROM job_sources WHERE id=?", (source_id,))
    fails = (row["fail_count"] if row else 0) + 1
    wait = CIRCUIT_COOLDOWN if fails >= CIRCUIT_THRESHOLD else min(CIRCUIT_COOLDOWN, ERROR_RETRY * 2 ** (fails - 1))
    next_run = (datetime.now(timezone.utc) + timedelta(seconds=wait)).strftime("%Y-%m-%dT%H:%M:%S.%fZ")
    db.execute("UPDATE job_sources SET last_run_at=?, last_status='error', last_error=?, fail_count=?, next_run_at=? WHERE id=?",
               (now_iso(), message[:2000], fails, next_run, source_id))
    return {"fail_count": fails, "next_run_at": next_run, "circuit_open": fails >= CIRCUIT_THRESHOLD}


def run_source(db: Database, source_id: int, client=None) -> dict:
    source = db.one("SELECT * FROM job_sources WHERE id=?", (source_id,))
    if not source:
        raise ValueError("source not found")
    spec = SEARCH_PROVIDERS.get(source["provider"])
    if spec:
        last = db.one("SELECT MAX(last_run_at) m FROM job_sources WHERE provider=? AND last_run_at IS NOT NULL",
                      (source["provider"],))["m"]
        if last and (datetime.now(timezone.utc) - datetime.fromisoformat(last.replace("Z", "+00:00"))).total_seconds() < spec["interval"]:
            return {"new": 0, "updated": 0, "unchanged": 0, "stale": 0, "closed": 0, "not_modified": True,
                    "skipped": "rate_limit"}
    try:
        jobs, etag, complete = fetch_source(source["provider"], source["tenant"], source["etag"], client)
    except Exception as exc:
        record_failure(db, source_id, str(exc) or exc.__class__.__name__)
        raise
    stats = {"new": 0, "updated": 0, "unchanged": 0, "stale": 0, "closed": 0, "not_modified": jobs is None}
    if jobs is not None:
        stats.update(upsert_jobs(db, source, jobs, complete))
    db.execute("UPDATE job_sources SET last_run_at=?, last_status='ok', last_error=NULL, fail_count=0, next_run_at=NULL, etag=?,"
               " last_complete_scan_at=COALESCE(?, last_complete_scan_at) WHERE id=?",
               (now_iso(), etag, now_iso() if complete else None, source_id))
    return stats
