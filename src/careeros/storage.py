"""Start-up recovery for a full data volume (small hosted volumes such as Railway's trial volume).

On a full volume SQLite cannot even run the writes that would free space, so a pending migration crash-loops.
`compact_if_needed` builds a compacted copy on the container's scratch disk, prunes only re-fetchable shared catalogue
data there (derived match scores, then closed and oldest jobs that no user record references), checks the copy, and
swaps it in. User data (accounts, facts, resumes, applications, outreach, settings) is never pruned."""
from __future__ import annotations

import os
import shutil
import sqlite3
import sys
import tempfile
from pathlib import Path

LOW_FREE_BYTES = 48 * 1024 * 1024
LOW_FREE_SHARE = 0.05
TARGET_SHARE = 0.40  # compacted database aims for this share of the volume
DERIVED = ("job_scores", "job_analysis")  # recomputable; never keep a job alive on their account
BATCH = 2000


def _usage(path: Path) -> tuple[int, int]:
    usage = shutil.disk_usage(path)
    return usage.total, usage.free


def _db_files(db_path: Path) -> list[Path]:
    return [db_path, db_path.with_name(db_path.name + "-wal"), db_path.with_name(db_path.name + "-shm")]


def _size(db_path: Path) -> int:
    return sum(p.stat().st_size for p in _db_files(db_path) if p.exists())


def needs_compaction(db_path: Path) -> bool:
    if not db_path.exists():
        return False
    total, free = _usage(db_path.parent)
    return free < max(LOW_FREE_BYTES, int(total * LOW_FREE_SHARE))


def _job_references(conn: sqlite3.Connection) -> list[tuple[str, str]]:
    """Every (table, column) outside the derived tables that can point at a job: foreign keys and job_id columns."""
    refs = set()
    tables = [r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%'")]
    for table in tables:
        if table in DERIVED or table == "jobs":
            continue
        for fk in conn.execute(f'PRAGMA foreign_key_list("{table}")'):
            if fk[2] == "jobs":
                refs.add((table, fk[3]))
        for col in conn.execute(f'PRAGMA table_info("{table}")'):
            if col[1] == "job_id":
                refs.add((table, "job_id"))
    return sorted(refs)


def _used_bytes(conn: sqlite3.Connection) -> int:
    pages, free, size = (conn.execute(f"PRAGMA {p}").fetchone()[0] for p in ("page_count", "freelist_count", "page_size"))
    return (pages - free) * size


def _delete_jobs(conn: sqlite3.Connection, where: str, refs: list[tuple[str, str]], limit: int | None = None) -> int:
    keep = "".join(f' AND id NOT IN (SELECT "{c}" FROM "{t}" WHERE "{c}" IS NOT NULL)' for t, c in refs)
    order = " ORDER BY COALESCE(last_seen_at, first_seen_at), id LIMIT ?" if limit else ""
    ids = [r[0] for r in conn.execute(f"SELECT id FROM jobs WHERE {where}{keep}{order}", (limit,) if limit else ())]
    if not ids:
        return 0
    conn.execute("CREATE TEMP TABLE IF NOT EXISTS prune_ids (id INTEGER PRIMARY KEY)")
    conn.execute("DELETE FROM prune_ids")
    conn.executemany("INSERT INTO prune_ids VALUES (?)", ((i,) for i in ids))
    for table in DERIVED:
        if conn.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name=?", (table,)).fetchone():
            conn.execute(f'DELETE FROM "{table}" WHERE job_id IN (SELECT id FROM prune_ids)')
    conn.execute("DELETE FROM jobs WHERE id IN (SELECT id FROM prune_ids)")
    return len(ids)


def compact_if_needed(db_path: Path | str, scratch_dir: Path | str | None = None) -> dict | None:
    """Return a summary when the database was compacted, else None. Safe to call on every start-up."""
    db_path = Path(db_path)
    if not needs_compaction(db_path):
        return None
    scratch = Path(scratch_dir or tempfile.gettempdir())
    scratch.mkdir(parents=True, exist_ok=True)
    before = _size(db_path)
    if _usage(scratch)[1] < before * 2.2:
        print(f"storage: volume nearly full but no scratch space to compact {db_path}", file=sys.stderr)
        return None
    total = _usage(db_path.parent)[0]
    work = scratch / f"careeros-compact-{os.getpid()}.db"
    work.unlink(missing_ok=True)
    swapped = originals_gone = False
    try:
        src = sqlite3.connect(str(db_path), timeout=30)
        try:
            src.execute("VACUUM INTO ?", (str(work),))
        finally:
            src.close()
        conn = sqlite3.connect(str(work), isolation_level=None)
        try:
            conn.execute("PRAGMA journal_mode=DELETE")
            conn.execute("PRAGMA foreign_keys=OFF")
            removed = 0
            if conn.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='jobs'").fetchone():
                refs = _job_references(conn)
                conn.execute("BEGIN")
                if conn.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='job_scores'").fetchone():
                    conn.execute("DELETE FROM job_scores")
                removed += _delete_jobs(conn, "status='closed'", refs)
                target = int(total * TARGET_SHARE)
                while _used_bytes(conn) > target:
                    n = _delete_jobs(conn, "1=1", refs, BATCH)
                    if not n:
                        break
                    removed += n
                conn.execute("COMMIT")
            conn.execute("VACUUM")
            if conn.execute("PRAGMA integrity_check").fetchone()[0] != "ok":
                raise RuntimeError("compacted copy failed its integrity check")
        finally:
            conn.close()
        after = work.stat().st_size
        if after >= before:
            return None
        staged = db_path.with_name(db_path.name + ".compacted")
        for path in _db_files(db_path):
            path.unlink(missing_ok=True)
        originals_gone = True
        shutil.copyfile(work, staged)
        if staged.stat().st_size != after:
            raise RuntimeError("compacted copy was not written completely")
        os.replace(staged, db_path)
        swapped = True
        summary = {"before_bytes": before, "after_bytes": after, "jobs_removed": removed}
        print(f"storage: volume was full; compacted {db_path.name} {before // 2**20} MB -> {after // 2**20} MB, "
              f"removed {removed} catalogue jobs (user data untouched)", file=sys.stderr)
        return summary
    finally:
        if originals_gone and not swapped:
            print(f"storage: could not write the compacted database; the only copy is {work}", file=sys.stderr)
        else:
            work.unlink(missing_ok=True)
