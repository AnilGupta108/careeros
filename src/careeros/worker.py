from __future__ import annotations

import json
import threading
import time
from datetime import datetime, timedelta, timezone
from typing import Callable

from . import tenancy
from .db import Database
from .util import now_iso, parse_iso

STALE_LOCK_MINUTES = 15
HEARTBEAT_STALE_SECONDS = 90  # an idle worker beats every 1-2 s; a silent one past this is reported offline
Handler = Callable[[Database, dict], dict]


def _iso(dt: datetime) -> str:
    return dt.strftime("%Y-%m-%dT%H:%M:%S.%fZ")


def enqueue(db: Database, kind: str, payload: dict | None = None, idem_key: str | None = None,
            delay_seconds: int = 0, max_attempts: int = 3) -> int | None:
    """Add a job. A repeated idempotency key returns the original id instead of enqueuing again.

    The job runs as the user who enqueued it (if any); scheduled workspace jobs have no owner."""
    owner = tenancy.owner_or_none()
    if idem_key and owner is not None:
        idem_key = f"u{owner}:{idem_key}"
    run_after = _iso(datetime.now(timezone.utc) + timedelta(seconds=delay_seconds))
    with db.tx() as conn:
        if idem_key:
            row = conn.execute("SELECT id FROM worker_jobs WHERE idem_key=?", (idem_key,)).fetchone()
            if row:
                return row["id"]
        return conn.execute(
            "INSERT INTO worker_jobs (kind, payload, idem_key, run_after, max_attempts, created_at, owner_id) VALUES (?,?,?,?,?,?,?)",
            (kind, json.dumps(payload or {}), idem_key, run_after, max_attempts, now_iso(), owner)).lastrowid


def recover_stale(db: Database) -> int:
    cutoff = _iso(datetime.now(timezone.utc) - timedelta(minutes=STALE_LOCK_MINUTES))
    with db.tx() as conn:
        return conn.execute("UPDATE worker_jobs SET status='queued', locked_at=NULL, last_error='lock expired' "
                            "WHERE status='running' AND locked_at < ?", (cutoff,)).rowcount


def claim(db: Database, kinds: frozenset | None = None, exclude: frozenset | None = None) -> dict | None:
    """Atomically take the next due job. A worker can be limited to some kinds, or skip some kinds."""
    where, args = ["status='queued'", "run_after<=?"], [now_iso()]
    if kinds:
        where.append(f"kind IN ({','.join('?' * len(kinds))})")
        args += sorted(kinds)
    if exclude:
        where.append(f"kind NOT IN ({','.join('?' * len(exclude))})")
        args += sorted(exclude)
    with db.tx() as conn:
        row = conn.execute(
            "UPDATE worker_jobs SET status='running', locked_at=?, attempts=attempts+1 WHERE id=("
            f" SELECT id FROM worker_jobs WHERE {' AND '.join(where)} ORDER BY run_after, id LIMIT 1) RETURNING *",
            (now_iso(), *args)).fetchone()
        return dict(row) if row else None


def run_one(db: Database, handlers: dict[str, Handler], kinds: frozenset | None = None,
            exclude: frozenset | None = None, on_claim: Callable[[dict | None], None] | None = None) -> bool:
    job = claim(db, kinds, exclude)
    if not job:
        return False
    if on_claim:
        on_claim(job)
    try:
        handler = handlers.get(job["kind"])
        if handler is None:
            raise RuntimeError(f"no handler for {job['kind']}")
        with tenancy.as_owner(job.get("owner_id")):
            result = handler(db, json.loads(job["payload"]))
        db.execute("UPDATE worker_jobs SET status='done', result=?, finished_at=?, locked_at=NULL WHERE id=?",
                   (json.dumps(result)[:20000], now_iso(), job["id"]))
    except Exception as exc:
        message = f"{exc.__class__.__name__}: {exc}"[:2000]
        if job["attempts"] >= job["max_attempts"]:
            db.execute("UPDATE worker_jobs SET status='dead', last_error=?, finished_at=?, locked_at=NULL WHERE id=?",
                       (message, now_iso(), job["id"]))
        else:
            backoff = _iso(datetime.now(timezone.utc) + timedelta(seconds=30 * 2 ** job["attempts"]))
            db.execute("UPDATE worker_jobs SET status='queued', last_error=?, run_after=?, locked_at=NULL WHERE id=?",
                       (message, backoff, job["id"]))
    finally:
        if on_claim:
            on_claim(None)
    return True


def tick_schedules(db: Database) -> int:
    now, fired = datetime.now(timezone.utc), 0
    for s in db.query("SELECT * FROM schedules WHERE enabled=1"):
        last = parse_iso(s["last_run_at"])
        if last is None or now - last >= timedelta(minutes=s["interval_minutes"]):
            with tenancy.as_owner(None):
                enqueue(db, s["kind"], json.loads(s["payload"]), idem_key=f"sched:{s['id']}:{now.strftime('%Y%m%d%H%M')}")
            db.execute("UPDATE schedules SET last_run_at=? WHERE id=?", (now_iso(), s["id"]))
            fired += 1
    return fired


class Worker(threading.Thread):
    def __init__(self, db: Database, handlers: dict[str, Handler], name: str = "careeros-worker",
                 kinds: frozenset | None = None, exclude: frozenset | None = None, scheduler: bool = True) -> None:
        super().__init__(daemon=True, name=name)
        self.db, self.handlers = db, handlers
        self.kinds, self.exclude, self.scheduler = kinds, exclude, scheduler
        self.stop_event = threading.Event()
        self.paused = False
        self.heartbeat: str | None = None
        self.current: str | None = None
        self.current_since: str | None = None

    def _on_claim(self, job: dict | None) -> None:
        self.current = f"{job['kind']} #{job['id']}" if job else None
        self.current_since = now_iso() if job else None

    def healthy(self) -> bool:
        """Thread alive and either beating recently or busy with a claimed job (handlers block the beat)."""
        if not self.is_alive():
            return False
        if self.current:
            return True
        beat = parse_iso(self.heartbeat)
        return beat is not None and (datetime.now(timezone.utc) - beat).total_seconds() <= HEARTBEAT_STALE_SECONDS

    def run(self) -> None:
        last_tick = 0.0
        while not self.stop_event.is_set():
            self.heartbeat = now_iso()
            try:
                if self.scheduler and time.monotonic() - last_tick >= 30:
                    last_tick = time.monotonic()
                    recover_stale(self.db)
                    tick_schedules(self.db)
                    from .sync import enqueue_live_sync
                    enqueue_live_sync(self.db)
                if not self.paused and run_one(self.db, self.handlers, self.kinds, self.exclude, self._on_claim):
                    continue
            except Exception:
                pass
            self.stop_event.wait(1 if self.kinds else 2)

    def stop(self) -> None:
        self.stop_event.set()


class WorkerPool:
    """One dedicated live-sync worker (which also runs the scheduler) plus `size` general workers, so a sync sweep
    never delays pack preparation, careers-page scans, or AI work — and those run in parallel with each other."""

    SYNC_KINDS = frozenset({"live_sync"})

    def __init__(self, db: Database, handlers: dict[str, Handler], size: int = 3) -> None:
        size = max(1, min(int(size), 8))
        self.pause_info: dict | None = None
        self.workers = [Worker(db, handlers, "careeros-sync", kinds=self.SYNC_KINDS, scheduler=True)] + [
            Worker(db, handlers, f"careeros-worker-{i + 1}", exclude=self.SYNC_KINDS, scheduler=False) for i in range(size)]

    def start(self) -> None:
        for w in self.workers:
            w.start()

    def stop(self) -> None:
        for w in self.workers:
            w.stop()

    def is_alive(self) -> bool:
        return all(w.healthy() for w in self.workers)

    def pause(self, reason: str = "user", by: str = "") -> None:
        self.paused = True
        self.pause_info = {"reason": reason, "by": by, "at": now_iso()}

    def resume(self) -> None:
        self.paused = False
        self.pause_info = None

    @property
    def paused(self) -> bool:
        return all(w.paused for w in self.workers)

    @paused.setter
    def paused(self, value: bool) -> None:
        for w in self.workers:
            w.paused = bool(value)

    @property
    def heartbeat(self) -> str | None:
        beats = [w.heartbeat for w in self.workers if w.heartbeat]
        return min(beats) if beats else None

    def status(self) -> list[dict]:
        return [{"name": w.name, "alive": w.healthy(), "thread_alive": w.is_alive(), "paused": w.paused,
                 "heartbeat": w.heartbeat, "current": w.current, "current_since": w.current_since,
                 "role": "sync + scheduler" if w.scheduler else "general"} for w in self.workers]
