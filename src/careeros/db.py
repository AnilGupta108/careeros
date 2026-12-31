from __future__ import annotations

import sqlite3
from contextlib import contextmanager
from pathlib import Path
from typing import Any, Iterator

from .util import now_iso

MIGRATIONS: list[str] = [
    """
    CREATE TABLE users (
        id INTEGER PRIMARY KEY, username TEXT NOT NULL UNIQUE COLLATE NOCASE,
        password_hash TEXT NOT NULL, role TEXT NOT NULL CHECK (role IN ('admin','operator','viewer')),
        disabled INTEGER NOT NULL DEFAULT 0, failed_logins INTEGER NOT NULL DEFAULT 0,
        locked_until TEXT, created_at TEXT NOT NULL);
    CREATE TABLE sessions (
        token_hash TEXT PRIMARY KEY, user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
        csrf TEXT NOT NULL, created_at TEXT NOT NULL, expires_at TEXT NOT NULL, last_seen TEXT NOT NULL);
    CREATE TABLE settings (key TEXT PRIMARY KEY, value TEXT NOT NULL, updated_at TEXT NOT NULL, updated_by TEXT);
    CREATE TABLE credentials (
        id INTEGER PRIMARY KEY, name TEXT NOT NULL UNIQUE, provider TEXT NOT NULL DEFAULT '',
        ciphertext BLOB NOT NULL, created_at TEXT NOT NULL, rotated_at TEXT);
    CREATE TABLE audit_events (
        id INTEGER PRIMARY KEY, at TEXT NOT NULL, actor TEXT NOT NULL, action TEXT NOT NULL,
        entity TEXT NOT NULL DEFAULT '', entity_id TEXT NOT NULL DEFAULT '', detail TEXT NOT NULL DEFAULT '{}');
    CREATE TRIGGER audit_no_update BEFORE UPDATE ON audit_events BEGIN SELECT RAISE(ABORT,'audit_events is append-only'); END;
    CREATE TRIGGER audit_no_delete BEFORE DELETE ON audit_events BEGIN SELECT RAISE(ABORT,'audit_events is append-only'); END;

    CREATE TABLE candidate_facts (
        id INTEGER PRIMARY KEY, kind TEXT NOT NULL CHECK (kind IN
            ('skill','experience','education','credential','metric','preference','contact','authorization')),
        subject TEXT NOT NULL, body TEXT NOT NULL DEFAULT '', level TEXT NOT NULL DEFAULT 'listed'
            CHECK (level IN ('listed','project','role','production')),
        start_date TEXT, end_date TEXT, status TEXT NOT NULL DEFAULT 'proposed'
            CHECK (status IN ('proposed','verified','rejected')),
        verified_by TEXT, verified_at TEXT, created_at TEXT NOT NULL);
    CREATE TABLE fact_evidence (
        id INTEGER PRIMARY KEY, fact_id INTEGER NOT NULL REFERENCES candidate_facts(id) ON DELETE CASCADE,
        source TEXT NOT NULL, quote TEXT NOT NULL DEFAULT '', created_at TEXT NOT NULL);

    CREATE TABLE job_sources (
        id INTEGER PRIMARY KEY, provider TEXT NOT NULL, tenant TEXT NOT NULL, company TEXT NOT NULL DEFAULT '',
        enabled INTEGER NOT NULL DEFAULT 1, etag TEXT, last_run_at TEXT, last_status TEXT, last_error TEXT,
        last_complete_scan_at TEXT, created_at TEXT NOT NULL, UNIQUE (provider, tenant));
    CREATE TABLE jobs (
        id INTEGER PRIMARY KEY, source_id INTEGER REFERENCES job_sources(id) ON DELETE SET NULL,
        provider TEXT NOT NULL, tenant TEXT NOT NULL, external_id TEXT NOT NULL,
        title TEXT NOT NULL, company TEXT NOT NULL DEFAULT '', location TEXT NOT NULL DEFAULT '',
        remote INTEGER, employment_type TEXT, department TEXT, salary_min REAL, salary_max REAL,
        salary_currency TEXT, url TEXT NOT NULL DEFAULT '', apply_url TEXT NOT NULL DEFAULT '',
        description TEXT NOT NULL DEFAULT '', posted_at TEXT, source_updated_at TEXT,
        content_hash TEXT NOT NULL, injection_flags TEXT NOT NULL DEFAULT '[]',
        status TEXT NOT NULL DEFAULT 'open' CHECK (status IN ('open','stale','closed')),
        missed_scans INTEGER NOT NULL DEFAULT 0, first_seen_at TEXT NOT NULL, last_seen_at TEXT NOT NULL,
        UNIQUE (provider, tenant, external_id));
    CREATE INDEX idx_jobs_status ON jobs(status);
    CREATE TABLE job_scores (
        job_id INTEGER PRIMARY KEY REFERENCES jobs(id) ON DELETE CASCADE, score REAL NOT NULL,
        verdict TEXT NOT NULL, breakdown TEXT NOT NULL, formula_version TEXT NOT NULL, scored_at TEXT NOT NULL);

    CREATE TABLE resume_versions (
        id INTEGER PRIMARY KEY, job_id INTEGER REFERENCES jobs(id) ON DELETE SET NULL, title TEXT NOT NULL,
        content TEXT NOT NULL, validation TEXT NOT NULL, valid INTEGER NOT NULL,
        content_hash TEXT NOT NULL, created_at TEXT NOT NULL);
    CREATE TABLE applications (
        id INTEGER PRIMARY KEY, job_id INTEGER NOT NULL UNIQUE REFERENCES jobs(id) ON DELETE CASCADE,
        state TEXT NOT NULL, resume_id INTEGER REFERENCES resume_versions(id), approved_hash TEXT,
        approved_by TEXT, approved_at TEXT, evidence TEXT, notes TEXT NOT NULL DEFAULT '',
        created_at TEXT NOT NULL, updated_at TEXT NOT NULL);
    CREATE TABLE application_events (
        id INTEGER PRIMARY KEY, application_id INTEGER NOT NULL REFERENCES applications(id) ON DELETE CASCADE,
        at TEXT NOT NULL, actor TEXT NOT NULL, from_state TEXT, to_state TEXT NOT NULL, note TEXT NOT NULL DEFAULT '');

    CREATE TABLE worker_jobs (
        id INTEGER PRIMARY KEY, kind TEXT NOT NULL, payload TEXT NOT NULL DEFAULT '{}',
        idem_key TEXT UNIQUE, status TEXT NOT NULL DEFAULT 'queued'
            CHECK (status IN ('queued','running','done','failed','dead','cancelled')),
        attempts INTEGER NOT NULL DEFAULT 0, max_attempts INTEGER NOT NULL DEFAULT 3,
        run_after TEXT NOT NULL, locked_at TEXT, last_error TEXT, result TEXT,
        created_at TEXT NOT NULL, finished_at TEXT);
    CREATE TABLE schedules (
        id INTEGER PRIMARY KEY, name TEXT NOT NULL UNIQUE, kind TEXT NOT NULL, payload TEXT NOT NULL DEFAULT '{}',
        interval_minutes INTEGER NOT NULL, enabled INTEGER NOT NULL DEFAULT 1, last_run_at TEXT);
    CREATE TABLE integrations (
        id INTEGER PRIMARY KEY, name TEXT NOT NULL UNIQUE, category TEXT NOT NULL DEFAULT '',
        status TEXT NOT NULL DEFAULT 'catalogued', notes TEXT NOT NULL DEFAULT '', credential_id INTEGER);
    """,
    """
    CREATE TABLE candidate_facts_new (
        id INTEGER PRIMARY KEY, kind TEXT NOT NULL CHECK (kind IN
            ('skill','experience','education','project','credential','metric','preference','contact','authorization')),
        subject TEXT NOT NULL, body TEXT NOT NULL DEFAULT '', level TEXT NOT NULL DEFAULT 'listed'
            CHECK (level IN ('listed','project','role','production')),
        start_date TEXT, end_date TEXT, status TEXT NOT NULL DEFAULT 'proposed'
            CHECK (status IN ('proposed','verified','rejected')),
        verified_by TEXT, verified_at TEXT, created_at TEXT NOT NULL);
    INSERT INTO candidate_facts_new
        SELECT id, kind, subject, body, level, start_date, end_date, status, verified_by, verified_at, created_at
        FROM candidate_facts;
    CREATE TABLE fact_evidence_new (
        id INTEGER PRIMARY KEY, fact_id INTEGER NOT NULL REFERENCES candidate_facts_new(id) ON DELETE CASCADE,
        source TEXT NOT NULL, quote TEXT NOT NULL DEFAULT '', created_at TEXT NOT NULL);
    INSERT INTO fact_evidence_new SELECT id, fact_id, source, quote, created_at FROM fact_evidence;
    DROP TABLE fact_evidence;
    DROP TABLE candidate_facts;
    ALTER TABLE candidate_facts_new RENAME TO candidate_facts;
    ALTER TABLE fact_evidence_new RENAME TO fact_evidence;
    """,
    """
    CREATE TABLE cover_letters (
        id INTEGER PRIMARY KEY, job_id INTEGER REFERENCES jobs(id) ON DELETE CASCADE,
        content TEXT NOT NULL, validation TEXT NOT NULL, valid INTEGER NOT NULL,
        content_hash TEXT NOT NULL, created_at TEXT NOT NULL);
    CREATE INDEX idx_cover_letters_job ON cover_letters(job_id);
    """,
    """
    CREATE TABLE llm_calls (
        id INTEGER PRIMARY KEY, at TEXT NOT NULL, purpose TEXT NOT NULL, provider_id TEXT NOT NULL,
        provider TEXT NOT NULL, model TEXT NOT NULL, ok INTEGER NOT NULL, status INTEGER, latency_ms INTEGER,
        input_tokens INTEGER, output_tokens INTEGER, error TEXT NOT NULL DEFAULT '');
    CREATE INDEX idx_llm_calls_at ON llm_calls(at);
    CREATE TABLE job_analysis (
        job_id INTEGER PRIMARY KEY REFERENCES jobs(id) ON DELETE CASCADE, content_hash TEXT NOT NULL,
        analysis TEXT NOT NULL, dropped TEXT NOT NULL DEFAULT '[]', model TEXT NOT NULL, created_at TEXT NOT NULL);
    """,
    """
    CREATE TABLE contacts (
        id INTEGER PRIMARY KEY, name TEXT NOT NULL DEFAULT '', title TEXT NOT NULL DEFAULT '',
        company TEXT NOT NULL DEFAULT '', company_domain TEXT NOT NULL DEFAULT '', email TEXT NOT NULL DEFAULT '',
        email_status TEXT NOT NULL DEFAULT 'none', email_source TEXT NOT NULL DEFAULT '',
        linkedin_url TEXT NOT NULL DEFAULT '', source TEXT NOT NULL DEFAULT 'manual',
        job_id INTEGER REFERENCES jobs(id) ON DELETE SET NULL, notes TEXT NOT NULL DEFAULT '',
        do_not_contact INTEGER NOT NULL DEFAULT 0, created_at TEXT NOT NULL, updated_at TEXT NOT NULL);
    CREATE UNIQUE INDEX idx_contacts_email ON contacts(lower(email)) WHERE email <> '';
    CREATE INDEX idx_contacts_company ON contacts(company_domain);
    CREATE TABLE enrichment_runs (
        id INTEGER PRIMARY KEY, contact_id INTEGER REFERENCES contacts(id) ON DELETE CASCADE,
        subject TEXT NOT NULL DEFAULT '', steps TEXT NOT NULL DEFAULT '[]', result TEXT NOT NULL DEFAULT '{}',
        created_at TEXT NOT NULL);
    CREATE TABLE research_runs (
        id INTEGER PRIMARY KEY, subject TEXT NOT NULL, question TEXT NOT NULL, status TEXT NOT NULL DEFAULT 'done',
        result TEXT NOT NULL DEFAULT '{}', sources TEXT NOT NULL DEFAULT '[]', model TEXT NOT NULL DEFAULT '',
        created_by TEXT NOT NULL DEFAULT '', created_at TEXT NOT NULL);
    CREATE TABLE sequences (
        id INTEGER PRIMARY KEY, name TEXT NOT NULL, goal TEXT NOT NULL DEFAULT '', steps TEXT NOT NULL DEFAULT '[]',
        active INTEGER NOT NULL DEFAULT 1, created_at TEXT NOT NULL);
    CREATE TABLE outreach (
        id INTEGER PRIMARY KEY, contact_id INTEGER NOT NULL REFERENCES contacts(id) ON DELETE CASCADE,
        sequence_id INTEGER REFERENCES sequences(id) ON DELETE SET NULL,
        job_id INTEGER REFERENCES jobs(id) ON DELETE SET NULL, provider TEXT NOT NULL DEFAULT '',
        step_index INTEGER NOT NULL DEFAULT 0, status TEXT NOT NULL DEFAULT 'draft',
        subject TEXT NOT NULL DEFAULT '', body TEXT NOT NULL DEFAULT '', thread_id TEXT NOT NULL DEFAULT '',
        due_at TEXT, sent_at TEXT, replied_at TEXT, ai_model TEXT NOT NULL DEFAULT '', warnings TEXT NOT NULL DEFAULT '[]',
        created_at TEXT NOT NULL, updated_at TEXT NOT NULL);
    CREATE INDEX idx_outreach_status ON outreach(status, due_at);
    CREATE TABLE chat_messages (
        id INTEGER PRIMARY KEY, thread TEXT NOT NULL DEFAULT 'default', role TEXT NOT NULL, content TEXT NOT NULL,
        meta TEXT NOT NULL DEFAULT '{}', created_at TEXT NOT NULL);
    CREATE INDEX idx_chat_thread ON chat_messages(thread, id);
    """,
    """
    CREATE TABLE cloud_provider_state (
        provider TEXT PRIMARY KEY, last_health_at TEXT, last_health_ok INTEGER, last_health_reason TEXT NOT NULL DEFAULT ''
    );
    """,
    """
    ALTER TABLE users ADD COLUMN totp_secret_enc BLOB;
    ALTER TABLE users ADD COLUMN totp_enabled INTEGER NOT NULL DEFAULT 0;
    ALTER TABLE users ADD COLUMN totp_last_step INTEGER NOT NULL DEFAULT 0;
    CREATE TABLE recovery_codes (
        id INTEGER PRIMARY KEY, user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
        code_hash TEXT NOT NULL, used_at TEXT, created_at TEXT NOT NULL);
    CREATE INDEX idx_recovery_codes_user ON recovery_codes(user_id);
    CREATE TABLE mfa_challenges (
        token_hash TEXT PRIMARY KEY, user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
        via TEXT NOT NULL, attempts INTEGER NOT NULL DEFAULT 0, created_at TEXT NOT NULL, expires_at TEXT NOT NULL);
    """,
    """
    CREATE TABLE studio_builds (
        id INTEGER PRIMARY KEY, job_id INTEGER REFERENCES jobs(id) ON DELETE SET NULL,
        resume_id INTEGER NOT NULL REFERENCES resume_versions(id), template TEXT NOT NULL,
        title TEXT NOT NULL DEFAULT '', company TEXT NOT NULL DEFAULT '', score REAL, report TEXT NOT NULL DEFAULT '{}',
        version INTEGER NOT NULL DEFAULT 1, created_by TEXT NOT NULL, created_at TEXT NOT NULL, updated_at TEXT NOT NULL);
    CREATE INDEX idx_studio_builds_job ON studio_builds(job_id);
    CREATE TABLE studio_versions (
        id INTEGER PRIMARY KEY, build_id INTEGER NOT NULL REFERENCES studio_builds(id) ON DELETE CASCADE,
        version INTEGER NOT NULL, resume_id INTEGER NOT NULL REFERENCES resume_versions(id), template TEXT NOT NULL,
        score REAL, note TEXT NOT NULL DEFAULT '', created_by TEXT NOT NULL, created_at TEXT NOT NULL,
        UNIQUE (build_id, version));
    CREATE TABLE studio_plans (
        username TEXT PRIMARY KEY, plan TEXT NOT NULL CHECK (plan IN ('free','pro','premium')),
        updated_by TEXT NOT NULL, updated_at TEXT NOT NULL);
    CREATE TABLE studio_usage (
        username TEXT NOT NULL, day TEXT NOT NULL, kind TEXT NOT NULL, n INTEGER NOT NULL DEFAULT 0,
        PRIMARY KEY (username, day, kind));
    """,
]


def connect(path: Path | str, readonly: bool = False) -> sqlite3.Connection:
    if readonly:
        uri = Path(path).resolve().as_uri() + "?mode=ro"
        conn = sqlite3.connect(uri, uri=True, timeout=10, isolation_level=None)
    else:
        conn = sqlite3.connect(str(path), timeout=10, isolation_level=None)
        conn.execute("PRAGMA journal_mode=WAL")
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys=ON")
    conn.execute("PRAGMA busy_timeout=10000")
    return conn


def migrate(path: Path | str) -> int:
    conn = connect(path)
    try:
        version = conn.execute("PRAGMA user_version").fetchone()[0]
        for index, script in enumerate(MIGRATIONS[version:], start=version):
            conn.execute("BEGIN IMMEDIATE")
            try:
                for statement in _split(script):
                    conn.execute(statement)
                conn.execute(f"PRAGMA user_version={index + 1}")
                conn.execute("COMMIT")
            except Exception:
                conn.execute("ROLLBACK")
                raise
        return conn.execute("PRAGMA user_version").fetchone()[0]
    finally:
        conn.close()


def _split(script: str) -> list[str]:
    """Split on semicolons outside CREATE TRIGGER ... END bodies."""
    statements, buf, in_trigger = [], [], False
    for line in script.splitlines():
        stripped = line.strip()
        if not stripped:
            continue
        buf.append(line)
        if stripped.upper().startswith("CREATE TRIGGER"):
            in_trigger = True
        ends = stripped.endswith(";")
        if in_trigger:
            if stripped.upper().endswith("END;"):
                in_trigger = False
                statements.append("\n".join(buf))
                buf = []
        elif ends:
            statements.append("\n".join(buf))
            buf = []
    if buf:
        statements.append("\n".join(buf))
    return statements


class Database:
    def __init__(self, path: Path | str) -> None:
        self.path = Path(path)
        migrate(self.path)

    @contextmanager
    def tx(self) -> Iterator[sqlite3.Connection]:
        conn = connect(self.path)
        try:
            conn.execute("BEGIN IMMEDIATE")
            yield conn
            conn.execute("COMMIT")
        except BaseException:
            if conn.in_transaction:
                conn.execute("ROLLBACK")
            raise
        finally:
            conn.close()

    def query(self, sql: str, params: tuple | dict = ()) -> list[dict[str, Any]]:
        conn = connect(self.path)
        try:
            return [dict(row) for row in conn.execute(sql, params).fetchall()]
        finally:
            conn.close()

    def one(self, sql: str, params: tuple | dict = ()) -> dict[str, Any] | None:
        rows = self.query(sql, params)
        return rows[0] if rows else None

    def execute(self, sql: str, params: tuple | dict = ()) -> int:
        with self.tx() as conn:
            return conn.execute(sql, params).lastrowid or 0

    def audit(self, actor: str, action: str, entity: str = "", entity_id: str | int = "", detail: str = "{}",
              conn: sqlite3.Connection | None = None) -> None:
        sql = "INSERT INTO audit_events (at, actor, action, entity, entity_id, detail) VALUES (?,?,?,?,?,?)"
        args = (now_iso(), actor, action, entity, str(entity_id), detail)
        if conn is not None:
            conn.execute(sql, args)
        else:
            self.execute(sql, args)
