from __future__ import annotations

import json
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone

from .db import Database
from .discovery.adapters import SEARCH_PROVIDERS
from .discovery.catalog import db_full
from .discovery.ingest import run_source
from .util import now_iso, parse_iso
from . import tenancy

SETTING = "sync.live"
STATUS = "sync.status"
MIN_INTERVAL = 30  # direct ATS feeds are never polled faster than every 30 seconds per source
MAX_INTERVAL = 3600
ERROR_RETRY = 600
BUDGET_SECONDS = 25  # keeps one sweep inside the worker's 30-second cadence


def _interval(value) -> int:
    try:
        return min(MAX_INTERVAL, max(MIN_INTERVAL, int(value)))
    except (TypeError, ValueError):
        return MIN_INTERVAL


def get_config(db: Database) -> dict:
    row = db.one("SELECT value FROM settings WHERE key=?", (SETTING,))
    cfg = json.loads(row["value"]) if row else {}
    return {"enabled": bool(cfg.get("enabled", True)), "interval_seconds": _interval(cfg.get("interval_seconds", MIN_INTERVAL))}


def set_config(db: Database, enabled: bool, interval_seconds: int, actor: str) -> dict:
    cfg = {"enabled": bool(enabled), "interval_seconds": _interval(interval_seconds)}
    db.execute("INSERT INTO settings (key, value, updated_at, updated_by) VALUES (?,?,?,?) ON CONFLICT(key) DO UPDATE SET "
               "value=excluded.value, updated_at=excluded.updated_at, updated_by=excluded.updated_by",
               (SETTING, json.dumps(cfg), now_iso(), actor))
    return cfg


def _due(source: dict, interval: int, now: datetime) -> bool:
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
    sources = db.query("SELECT id, provider, tenant, last_run_at, last_status FROM job_sources WHERE enabled=1 "
                       "ORDER BY last_run_at IS NOT NULL, last_run_at")
    totals = {"checked": 0, "synced": 0, "skipped": 0, "errors": 0, "new": 0, "updated": 0, "closed": 0, "deferred": 0}
    errors: dict[str, str] = {}
    due = []
    for s in sources:
        if s["provider"] not in SEARCH_PROVIDERS and not _due(s, cfg["interval_seconds"], now):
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

    with ThreadPoolExecutor(max_workers=PARALLEL, thread_name_prefix="careeros-sync") as pool:
        outcomes = list(pool.map(one, due))
    for s, kind, r in outcomes:
        if kind == "deferred":
            totals["deferred"] += 1
            continue
        totals["checked"] += 1
        if kind == "error":
            totals["errors"] += 1
            errors[f"{s['provider']}/{s['tenant']}"] = str(r)[:200]
            continue
        if r.get("skipped"):
            totals["skipped"] += 1
            continue
        totals["synced"] += 1
        for k in ("new", "updated", "closed"):
            totals[k] += r.get(k, 0)
    return {**totals, "errors_detail": dict(list(errors.items())[:10]), "finished_at": now_iso()}


def auto_seed(db: Database) -> int:
    """A fresh install has no sources, so import the largest open boards once. Disable with CAREEROS_AUTO_SEED=0."""
    import os
    from .discovery.catalog import CatalogError, import_catalog
    if os.environ.get("CAREEROS_AUTO_SEED", "1") == "0" or db.one("SELECT 1 FROM job_sources WHERE provider != 'manual' LIMIT 1"):
        return 0
    try:
        return import_catalog(db, int(os.environ.get("CAREEROS_AUTO_SEED_COUNT", "500")), None, "system")["added"]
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
    result["new_today"] = (prev.get("new_today", 0) if prev.get("day") == today else 0) + result["new"]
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
    slot = int(time.time() // cfg["interval_seconds"])
    return enqueue(db, "live_sync", idem_key=f"live_sync:{cfg['interval_seconds']}:{slot}", max_attempts=1)
