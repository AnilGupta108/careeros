"""Per-user data isolation.

Every personal row (facts, resumes, applications, scores, contacts, chat, studio builds, personal settings and
credentials) carries ``owner_id``. The signed-in user is held in a context variable for the duration of one request
or one background job, and SQLite reads it through the ``current_owner()`` SQL function:

* inserts into personal tables get ``owner_id`` filled by a trigger, and fail if no owner is set (fail closed);
* reads filter with ``owner_id = current_owner()``.

Workspace data (job catalogue, sources, schedules, cloud/AI configuration, audit log) is shared and has no owner.
"""
from __future__ import annotations

import contextvars
import json
import sqlite3
from contextlib import contextmanager
from typing import Any, Iterator

_owner: contextvars.ContextVar[int | None] = contextvars.ContextVar("careeros_owner", default=None)

# Tables whose rows belong to one user. Each has an ``owner_id`` column plus fill/guard triggers (see db.py).
PERSONAL_TABLES = (
    "candidate_facts", "job_scores", "resume_versions", "applications", "cover_letters", "contacts",
    "enrichment_runs", "research_runs", "sequences", "outreach", "chat_messages", "studio_builds", "user_settings",
)

# Settings keys that describe one person rather than the workspace. Stored in ``user_settings``.
PERSONAL_SETTINGS = (
    "matching.prefs", "profile.name", "autopilot.config", "outreach.daily_cap", "outreach.seeded", "outreach.mail_user",
    "outreach.suppressed", "ui.prefs",
)


class NoOwner(RuntimeError):
    """Raised when personal data is touched outside a signed-in request or an owned background job."""


def owner() -> int:
    uid = _owner.get()
    if uid is None:
        raise NoOwner("no signed-in user for personal data")
    return uid


def owner_or_none() -> int | None:
    return _owner.get()


def set_owner(uid: int | None) -> contextvars.Token:
    return _owner.set(int(uid) if uid is not None else None)


def reset_owner(token: contextvars.Token) -> None:
    _owner.reset(token)


@contextmanager
def as_owner(uid: int | None) -> Iterator[None]:
    token = set_owner(uid)
    try:
        yield
    finally:
        _owner.reset(token)


def sql_current_owner() -> int:
    """Registered on every SQLite connection as ``current_owner()``. Raising aborts the statement."""
    uid = _owner.get()
    if uid is None:
        raise sqlite3.DatabaseError("no signed-in user for personal data")
    return uid


def register(conn: sqlite3.Connection) -> None:
    conn.create_function("current_owner", 0, sql_current_owner)


def user_ids(db: Any) -> list[int]:
    return [r["id"] for r in db.query("SELECT id FROM users WHERE disabled=0 ORDER BY id")]


def get_setting(db: Any, key: str, default: Any = None) -> Any:
    row = db.one("SELECT value FROM user_settings WHERE owner_id=current_owner() AND key=?", (key,))
    if not row:
        return default
    try:
        return json.loads(row["value"])
    except ValueError:
        return default


def get_setting_row(db: Any, key: str) -> dict | None:
    return db.one("SELECT key, value, updated_at, updated_by FROM user_settings WHERE owner_id=current_owner() AND key=?", (key,))


def put_setting(db: Any, key: str, value: Any, actor: str, conn: sqlite3.Connection | None = None) -> None:
    from .util import now_iso
    sql = ("INSERT INTO user_settings (owner_id, key, value, updated_at, updated_by) VALUES (current_owner(),?,?,?,?) "
           "ON CONFLICT(owner_id, key) DO UPDATE SET value=excluded.value, updated_at=excluded.updated_at, "
           "updated_by=excluded.updated_by")
    args = (key, json.dumps(value), now_iso(), actor)
    if conn is not None:
        conn.execute(sql, args)
    else:
        db.execute(sql, args)
