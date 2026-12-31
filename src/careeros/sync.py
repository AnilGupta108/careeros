from __future__ import annotations

import json
import os
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone

from .db import Database
from .discovery.adapters import SEARCH_PROVIDERS
from .discovery.catalog import db_full
from .discovery.ingest import archive_stale, backfill_dedupe_keys, run_source
from .runtime import detect
from .util import now_iso, parse_iso
from . import tenancy

SETTING = "sync.live"
STATUS = "sync.status"
MIN_INTERVAL = 30  # direct ATS feeds are never polled faster than every 30 seconds per source
LOW_RESOURCE_MIN_INTERVAL = 900  # hosted/low-resource mode: a source is refreshed at most every 15 minutes
MAX_INTERVAL = 86400
DEFAULT_INTERVAL = 6 * 3600  # per-source refresh; override with CAREEROS_SYNC_INTERVAL_SECONDS
ERROR_RETRY = 600  # first retry after a failure; doubles per consecutive failure
CIRCUIT_THRESHOLD = 5  # consecutive failures that open the circuit
CIRCUIT_COOLDOWN = 24 * 3600
BUDGET_SECONDS = 25  # keeps one sweep short so other queued work is never starved


def min_interval() -> int:
    return LOW_RESOURCE_MIN_INTERVAL if detect().low_resource else MIN_INTERVAL


def default_interval() -> int:
    try:
        return int(os.environ.get("CAREEROS_SYNC_INTERVAL_SECONDS") or DEFAULT_INTERVAL)
    except ValueError:
        return DEFAULT_INTERVAL


def parallel() -> int:
    try:
        return max(1, min(8, int(os.environ.get("CAREEROS_SYNC_PARALLEL") or (1 if detect().low_resource else PARALLEL))))
    except ValueError:
        return 1


def sweep_seconds(interval: int) -> int:
    """How often the scheduler looks for due sources (each sweep only fetches what is due)."""
    try:
        cadence = int(os.environ.get("CAREEROS_SYNC_SWEEP_SECONDS") or (300 if detect().low_resource else 60))
    except ValueError:
        cadence = 300
    return max(30, min(interval, cadence))


def _interval(value) -> int:
    try:
        return min(MAX_INTERVAL, max(min_interval(), int(value)))
    except (TypeError, ValueError):
        return max(min_interval(), min(MAX_INTERVAL, default_interval()))


def get_config(db: Database) -> dict:
    row = db.one("SELECT value FROM settings WHERE key=?", (SETTING,))
    cfg = json.loads(row["value"]) if row else {}
    return {"enabled": bool(cfg.get("enabled", True)),
            "interval_seconds": _interval(cfg.get("interval_seconds", default_interval()))}


def set_config(db: Database, enabled: bool, interval_seconds: int, actor: str) -> dict:
    cfg = {"enabled": bool(enabled), "interval_seconds": _interval(interval_seconds)}
    db.execute("INSERT INTO settings (key, value, updated_at, updated_by) VALUES (?,?,?,?) ON CONFLICT(key) DO UPDATE SET "
               "value=excluded.value, updated_at=excluded.updated_at, updated_by=excluded.updated_by",
               (SETTING, json.dumps(cfg), now_iso(), actor))
    return cfg


def _due(source: dict, interval: int, now: datetime) -> bool:
    backoff = parse_iso(source.get("next_run_at"))
    if backoff is not None:
        return now >= backoff
    last = parse_iso(source["last_run_at"])
    if last is None:
        return True
    wait = ERROR_RETRY if source["last_status"] == "error" else interval
    return (now - last).total_seconds() >= wait


PARALLEL = 4  # sources fetched at once in one sweep (different employers' boards; each is still polled ≤ once per interval)


def sync_due(db: Database, budget: float = BUDGET_SECONDS, client=None) -> dict:
    """Refresh every enabled source that is due, oldest first, a few in parallel. Keyword-search aggregators keep the
    provider's own minimum interval (see SEARCH_PROVIDERS), so they are skipped until that window passes."""
    cfg, now, started = get_config(db), datetime.now(timezone.utc), time.monotonic()
    if db_full(db):
        return {"checked": 0, "synced": 0, "skipped": 0, "errors": 0, "new": 0, "updated": 0, "closed": 0, "deferred": 0,
                "storage_full": True, "errors_detail": {}, "finished_at": now_iso()}
    sources = db.query("SELECT id, provider, tenant, last_run_at, last_status, next_run_at, fail_count FROM job_sources "
                       "WHERE enabled=1 ORDER BY last_run_at IS NOT NULL, last_run_at")
    totals = {"checked": 0, "synced": 0, "skipped": 0, "errors": 0, "new": 0, "updated": 0, "closed": 0, "deferred": 0,
              "duplicates": 0, "capped": 0, "backing_off": 0}
    errors: dict[str, str] = {}
    due = []
    for s in sources:
        backing_off = s.get("next_run_at") and not _due(s, cfg["interval_seconds"], now)
        if backing_off:
            totals["backing_off"] += 1
            totals["skipped"] += 1
        elif s["provider"] not in SEARCH_PROVIDERS and not _due(s, cfg["interval_seconds"], now):
            totals["skipped"] += 1
        else:
            due.append(s)

    def one(s: dict):
        if time.monotonic() - started > budget or db_full(db):
            return s, "deferred", None
        try:
            return s, "ok", run_source(db, s["id"], client)
        except Exception as exc:
            return s, "error", exc

    with ThreadPoolExecutor(max_workers=parallel(), thread_name_prefix="careeros-sync") as pool:
        outcomes = list(pool.map(one, due))
    for s, kind, r in outcomes:
        if kind == "deferred":
            totals["deferred"] += 1
            continue
        if kind == "error":
            totals["checked"] += 1
            totals["errors"] += 1
            errors[f"{s['provider']}/{s['tenant']}"] = str(r)[:200]
            continue
        if r.get("skipped"):  # aggregator rate window: not fetched, so not counted as checked
            totals["skipped"] += 1
            continue
        totals["checked"] += 1
        totals["synced"] += 1
        for k in ("new", "updated", "closed", "duplicates", "capped"):
            totals[k] += r.get(k, 0)
    return {**totals, "errors_detail": dict(list(errors.items())[:10]), "finished_at": now_iso()}


def auto_seed(db: Database) -> int:
    """A fresh install has no sources, so import the largest open boards once (60 in low-resource mode, else 500).
    Disable with CAREEROS_AUTO_SEED=0."""
    from .discovery.catalog import CatalogError, import_catalog
    if os.environ.get("CAREEROS_AUTO_SEED", "1") == "0" or db.one("SELECT 1 FROM job_sources WHERE provider != 'manual' LIMIT 1"):
        return 0
    try:
        default = "60" if detect().low_resource else "500"
        return import_catalog(db, int(os.environ.get("CAREEROS_AUTO_SEED_COUNT", default)), None, "system")["added"]
    except (CatalogError, ValueError):
        return 0


def live_sync(db: Database, payload: dict | None = None) -> dict:
    """Worker handler: sweep due sources, then rescore and prepare packs only when something changed."""
    from .autopilot import prepare_matches
    from .matching import rescore_all
    cfg = get_config(db)
    if not cfg["enabled"] and not (payload or {}).get("force"):
        return {"disabled": True}
    seeded = auto_seed(db)
    result = sync_due(db)
    if seeded:
        result["auto_seeded"] = seeded
    backfill_dedupe_keys(db)
    result["archived"] = archive_stale(db)
    if result["new"] or result["updated"]:
        current = tenancy.owner_or_none()
        user_ids = [current] if current is not None else tenancy.user_ids(db)
        user_results = {}
        for uid in user_ids:
            with tenancy.as_owner(uid):
                if not db.one("SELECT 1 FROM candidate_facts WHERE owner_id=current_owner() AND kind='skill' AND status='verified' LIMIT 1"):
                    continue
                rescored = rescore_all(db)
                prepared = 0
                if result["new"]:
                    prepared = len(prepare_matches(db).get("prepared", []))
                user_results[uid] = {"rescored": rescored, "prepared": prepared}
        result["rescored"] = sum(r["rescored"] for r in user_results.values())
        if result["new"]:
            result["prepared"] = sum(r["prepared"] for r in user_results.values())
    prev = last_status(db) or {}
    today = result["finished_at"][:10]
    result["sweeps_today"] = (prev.get("sweeps_today", 0) if prev.get("day") == today else 0) + 1
    # Ground truth from the table, not a running sum of sweep counters (which re-counted churned rows).
    result["new_today"] = db.one("SELECT COUNT(*) n FROM jobs WHERE substr(first_seen_at,1,10)=?", (today,))["n"]
    health = db.one("SELECT COUNT(*) total, COALESCE(SUM(enabled),0) enabled, COALESCE(SUM(enabled=1 AND last_status='error'),0) failing, "
                    "COALESCE(SUM(enabled=1 AND fail_count>=?),0) circuit_open FROM job_sources", (CIRCUIT_THRESHOLD,))
    result["sources"] = health
    result["day"] = today
    result["last_change_at"] = result["finished_at"] if (result["new"] or result["updated"] or result["closed"]) else prev.get("last_change_at")
    db.execute("INSERT INTO settings (key, value, updated_at, updated_by) VALUES (?,?,?,'sync') ON CONFLICT(key) DO UPDATE SET "
               "value=excluded.value, updated_at=excluded.updated_at", (STATUS, json.dumps(result), now_iso()))
    return result


def last_status(db: Database) -> dict | None:
    row = db.one("SELECT value FROM settings WHERE key=?", (STATUS,))
    return json.loads(row["value"]) if row else None


def enqueue_live_sync(db: Database) -> int | None:
    """Queue one sweep per interval slot unless sync is off or a sweep is already pending or running."""
    from .worker import enqueue
    cfg = get_config(db)
    if not cfg["enabled"]:
        return None
    if db.one("SELECT 1 FROM worker_jobs WHERE kind='live_sync' AND status IN ('queued','running')"):
        return None
    if not any_due(db, cfg["interval_seconds"]):
        return None
    cadence = sweep_seconds(cfg["interval_seconds"])
    slot = int(time.time() // cadence)
    return enqueue(db, "live_sync", idem_key=f"live_sync:{cadence}:{slot}", max_attempts=1)


def any_due(db: Database, interval: int) -> bool:
    """Cheap check so an idle scheduler does not queue empty sweeps. A fresh install (nothing seeded yet) counts as due."""
    if not db.one("SELECT 1 FROM job_sources WHERE provider != 'manual' LIMIT 1") and os.environ.get("CAREEROS_AUTO_SEED", "1") != "0":
        return True
    now = datetime.now(timezone.utc)
    cutoff = (now - timedelta(seconds=interval)).strftime("%Y-%m-%dT%H:%M:%S.%fZ")
    retry = (now - timedelta(seconds=ERROR_RETRY)).strftime("%Y-%m-%dT%H:%M:%S.%fZ")
    return bool(db.one(
        "SELECT 1 FROM job_sources WHERE enabled=1 AND ("
        " (next_run_at IS NOT NULL AND next_run_at<=?)"
        " OR (next_run_at IS NULL AND (last_run_at IS NULL OR (last_status='error' AND last_run_at<=?) OR last_run_at<=?))) LIMIT 1",
        (now_iso(), retry, cutoff)))
