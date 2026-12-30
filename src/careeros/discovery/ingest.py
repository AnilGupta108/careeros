from __future__ import annotations

import json
from datetime import datetime, timezone

from ..db import Database
from ..util import now_iso
from .adapters import SEARCH_PROVIDERS, FetchError, fetch_source

CLOSE_AFTER_MISSED_SCANS = 3


def upsert_jobs(db: Database, source: dict, jobs: list[dict], complete: bool) -> dict:
    """Upsert normalized jobs. Disappearance only counts after complete scans: stale first, closed after repeated misses."""
    now = now_iso()
    stats = {"new": 0, "updated": 0, "unchanged": 0, "stale": 0, "closed": 0}
    seen = set()
    with db.tx() as conn:
        for j in jobs:
            seen.add(j["external_id"])
            row = conn.execute("SELECT id, content_hash FROM jobs WHERE provider=? AND tenant=? AND external_id=?",
                               (j["provider"], j["tenant"], j["external_id"])).fetchone()
            values = (j["title"], j["company"] or source.get("company", ""), j["location"],
                      None if j["remote"] is None else int(bool(j["remote"])), j["employment_type"], j["department"],
                      j["salary_min"], j["salary_max"], j["salary_currency"], j["url"], j["apply_url"],
                      j["description"], j["posted_at"], j["source_updated_at"], j["content_hash"],
                      json.dumps(j["injection_flags"]))
            if row is None:
                conn.execute(
                    "INSERT INTO jobs (title, company, location, remote, employment_type, department, salary_min, salary_max,"
                    " salary_currency, url, apply_url, description, posted_at, source_updated_at, content_hash, injection_flags,"
                    " source_id, provider, tenant, external_id, first_seen_at, last_seen_at) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                    values + (source["id"], j["provider"], j["tenant"], j["external_id"], now, now))
                stats["new"] += 1
            elif row["content_hash"] != j["content_hash"]:
                conn.execute(
                    "UPDATE jobs SET title=?, company=?, location=?, remote=?, employment_type=?, department=?, salary_min=?,"
                    " salary_max=?, salary_currency=?, url=?, apply_url=?, description=?, posted_at=?, source_updated_at=?,"
                    " content_hash=?, injection_flags=?, status='open', missed_scans=0, last_seen_at=? WHERE id=?",
                    values + (now, row["id"]))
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
    except FetchError as exc:
        db.execute("UPDATE job_sources SET last_run_at=?, last_status='error', last_error=? WHERE id=?",
                   (now_iso(), str(exc), source_id))
        raise
    stats = {"new": 0, "updated": 0, "unchanged": 0, "stale": 0, "closed": 0, "not_modified": jobs is None}
    if jobs is not None:
        stats.update(upsert_jobs(db, source, jobs, complete))
    db.execute("UPDATE job_sources SET last_run_at=?, last_status='ok', last_error=NULL, etag=?,"
               " last_complete_scan_at=COALESCE(?, last_complete_scan_at) WHERE id=?",
               (now_iso(), etag, now_iso() if complete else None, source_id))
    return stats
