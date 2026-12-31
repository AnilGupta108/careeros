from careeros import sync
from careeros.worker import enqueue
from careeros.util import now_iso

from test_core import client, db  # noqa: F401


def _source(db, provider, tenant, **kw):
    return db.execute("INSERT INTO job_sources (provider, tenant, company, enabled, last_run_at, last_status, created_at) VALUES (?,?,?,1,?,?,?)",
                      (provider, tenant, tenant, kw.get("last"), kw.get("status"), now_iso()))


def test_sync_runs_only_due_sources_and_backs_off_errors(db, monkeypatch):
    calls = []

    def fake_run(_db, source_id, client=None):
        calls.append(source_id)
        return {"new": 2, "updated": 1, "closed": 0}

    monkeypatch.setattr(sync, "run_source", fake_run)
    never = _source(db, "greenhouse", "a")
    fresh = _source(db, "greenhouse", "b", last=now_iso(), status="ok")
    failed = _source(db, "lever", "c", last=now_iso(), status="error")
    out = sync.sync_due(db)
    assert calls == [never] and out["new"] == 2 and out["skipped"] == 2
    assert fresh not in calls and failed not in calls


def test_search_providers_defer_to_their_own_rate_limit(db):
    _source(db, "remoteok", "python", last=now_iso(), status="ok")
    out = sync.sync_due(db)  # real run_source: the 6-hour provider window skips it without a network call
    assert out["synced"] == 0 and out["skipped"] == 1


def test_sync_budget_defers_remaining_sources(db, monkeypatch):
    monkeypatch.setattr(sync, "run_source", lambda *a, **k: {})
    _source(db, "greenhouse", "a")
    assert sync.sync_due(db, budget=-1)["deferred"] == 1


def test_enqueue_is_single_flight_and_respects_toggle(db, monkeypatch):
    monkeypatch.setenv("CAREEROS_AUTO_SEED", "0")
    assert sync.enqueue_live_sync(db) is None  # nothing due: no empty sweep is queued
    _source(db, "greenhouse", "a")
    assert sync.enqueue_live_sync(db) is not None
    assert sync.enqueue_live_sync(db) is None  # one already queued
    db.execute("DELETE FROM worker_jobs")
    sync.set_config(db, False, 5, "me")
    assert sync.enqueue_live_sync(db) is None
    assert sync.get_config(db) == {"enabled": False, "interval_seconds": 30}  # never faster than 30s locally
    assert sync.set_config(db, True, 10**6, "me")["interval_seconds"] == sync.MAX_INTERVAL
    assert enqueue is not None


def test_live_sync_records_daily_totals(db, monkeypatch):
    monkeypatch.setattr(sync, "sync_due", lambda _db: {"checked": 1, "synced": 1, "skipped": 0, "errors": 0, "new": 0,
                                                     "updated": 0, "closed": 0, "deferred": 0, "errors_detail": {},
                                                     "finished_at": now_iso()})
    sync.live_sync(db)
    out = sync.live_sync(db)
    assert out["sweeps_today"] == 2 and out["new_today"] == 0 and sync.last_status(db)["sweeps_today"] == 2


def test_sync_worker_and_general_workers_take_separate_jobs(db):
    from careeros.worker import WorkerPool, claim
    enqueue(db, "live_sync")
    enqueue(db, "autopilot")
    pool = WorkerPool(db, {}, size=2)
    sync_w, general = pool.workers[0], pool.workers[1]
    assert claim(db, general.kinds, general.exclude)["kind"] == "autopilot"
    assert claim(db, general.kinds, general.exclude) is None  # never steals the sync sweep
    assert claim(db, sync_w.kinds, sync_w.exclude)["kind"] == "live_sync"
    pool.paused = True
    assert pool.paused and len(pool.status()) == 3
