import sqlite3
from pathlib import Path

from careeros import storage
from careeros.db import MIGRATIONS, Database

GB = 1024 ** 3


def v8_database(path: Path, jobs: int = 1500) -> None:
    conn = sqlite3.connect(path)
    for i, script in enumerate(MIGRATIONS[:8], start=1):
        conn.executescript(script)
        conn.execute(f"PRAGMA user_version={i}")
    conn.execute("INSERT INTO users (username, password_hash, role, created_at) VALUES ('boss','x','admin','x')")
    conn.execute("INSERT INTO candidate_facts (kind, subject, status, created_at) VALUES ('skill','Python','verified','x')")
    conn.execute("INSERT INTO job_sources (provider, tenant, company, created_at) VALUES ('greenhouse','t','T','x')")
    for n in range(jobs):
        conn.execute("INSERT INTO jobs (source_id, provider, tenant, external_id, title, company, description, content_hash, "
                     "status, first_seen_at, last_seen_at) VALUES (1,'greenhouse','t',?,?,?,?,'h',?,?,?)",
                     (str(n), f"Role {n}", "T", "python sql " * 400, "closed" if n % 10 == 0 else "open",
                      f"2026-01-{n % 28 + 1:02d}", f"2026-02-{n % 28 + 1:02d}"))
        conn.execute("INSERT INTO job_scores VALUES (?,50,'v','{}','2','x')", (n + 1,))
    conn.execute("INSERT INTO applications (job_id, state, created_at, updated_at) VALUES (1,'draft','x','x')")
    conn.commit()
    conn.close()


def fake_volume(monkeypatch, volume: Path, total: int, free: int) -> None:
    monkeypatch.setattr(storage, "_usage", lambda p: (total, free) if Path(p) == volume else (100 * GB, 50 * GB))


def test_full_volume_is_compacted_without_touching_user_data_then_migrates(tmp_path, monkeypatch):
    vol = tmp_path / "vol"
    vol.mkdir()
    db_path = vol / "careeros.db"
    v8_database(db_path)
    before = db_path.stat().st_size
    fake_volume(monkeypatch, vol, total=int(before * 1.5), free=1024)

    summary = storage.compact_if_needed(db_path, tmp_path / "scratch")

    assert summary and summary["after_bytes"] < before and summary["jobs_removed"] > 0
    conn = sqlite3.connect(db_path)
    assert conn.execute("PRAGMA integrity_check").fetchone()[0] == "ok"
    assert conn.execute("SELECT subject FROM candidate_facts").fetchall() == [("Python",)]
    assert conn.execute("SELECT 1 FROM jobs WHERE id=1").fetchone(), "job used by an application must be kept"
    assert conn.execute("SELECT COUNT(*) FROM jobs WHERE status='closed' AND id != 1").fetchone()[0] == 0
    assert conn.execute("SELECT COUNT(*) FROM job_scores").fetchone()[0] == 0
    conn.close()
    assert not list((tmp_path / "scratch").glob("*.db")) and not (vol / "careeros.db.compacted").exists()
    d = Database(db_path)
    assert d.one("PRAGMA user_version")["user_version"] == len(MIGRATIONS)
    assert d.one("SELECT owner_id FROM applications")["owner_id"] == d.one("SELECT id FROM users")["id"]


def test_nothing_happens_when_the_volume_has_room(tmp_path, monkeypatch):
    db_path = tmp_path / "careeros.db"
    v8_database(db_path, jobs=20)
    stamp = db_path.stat().st_mtime_ns
    fake_volume(monkeypatch, tmp_path, total=10 * GB, free=5 * GB)
    assert storage.compact_if_needed(db_path, tmp_path / "scratch") is None
    assert db_path.stat().st_mtime_ns == stamp


def test_no_scratch_space_leaves_database_alone(tmp_path, monkeypatch):
    db_path = tmp_path / "careeros.db"
    v8_database(db_path, jobs=20)
    stamp = db_path.stat().st_mtime_ns
    monkeypatch.setattr(storage, "_usage", lambda p: (10 * GB, 1024))
    assert storage.compact_if_needed(db_path, tmp_path / "scratch") is None
    assert db_path.stat().st_mtime_ns == stamp
