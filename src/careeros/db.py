from __future__ import annotations

import sqlite3
from contextlib import contextmanager
from pathlib import Path
from typing import Any, Iterator

from . import tenancy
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
    """
    -- Per-user isolation (see tenancy.py). Existing shared rows are attributed from the audit log, else the first admin.
    -- Scores are derived data: dropped first (never copied) so the rest of this migration reuses their pages on a small volume; rescored per user after start-up.
    DROP TABLE job_scores;
    CREATE TABLE job_scores (
        owner_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE, job_id INTEGER NOT NULL REFERENCES jobs(id) ON DELETE CASCADE,
        score REAL NOT NULL, verdict TEXT NOT NULL, breakdown TEXT NOT NULL, formula_version TEXT NOT NULL, scored_at TEXT NOT NULL,
        PRIMARY KEY (owner_id, job_id));
    ALTER TABLE candidate_facts ADD COLUMN owner_id INTEGER REFERENCES users(id) ON DELETE CASCADE;
    ALTER TABLE resume_versions ADD COLUMN owner_id INTEGER REFERENCES users(id) ON DELETE CASCADE;
    ALTER TABLE cover_letters ADD COLUMN owner_id INTEGER REFERENCES users(id) ON DELETE CASCADE;
    ALTER TABLE contacts ADD COLUMN owner_id INTEGER REFERENCES users(id) ON DELETE CASCADE;
    ALTER TABLE enrichment_runs ADD COLUMN owner_id INTEGER REFERENCES users(id) ON DELETE CASCADE;
    ALTER TABLE research_runs ADD COLUMN owner_id INTEGER REFERENCES users(id) ON DELETE CASCADE;
    ALTER TABLE sequences ADD COLUMN owner_id INTEGER REFERENCES users(id) ON DELETE CASCADE;
    ALTER TABLE outreach ADD COLUMN owner_id INTEGER REFERENCES users(id) ON DELETE CASCADE;
    ALTER TABLE chat_messages ADD COLUMN owner_id INTEGER REFERENCES users(id) ON DELETE CASCADE;
    ALTER TABLE studio_builds ADD COLUMN owner_id INTEGER REFERENCES users(id) ON DELETE CASCADE;
    ALTER TABLE worker_jobs ADD COLUMN owner_id INTEGER;
    ALTER TABLE sessions ADD COLUMN view_as INTEGER REFERENCES users(id) ON DELETE SET NULL;
    CREATE INDEX idx_job_scores_job ON job_scores(job_id);
    CREATE INDEX idx_job_scores_rank ON job_scores(owner_id, score DESC);
    CREATE TABLE applications_new (
        id INTEGER PRIMARY KEY, owner_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
        job_id INTEGER NOT NULL REFERENCES jobs(id) ON DELETE CASCADE,
        state TEXT NOT NULL, resume_id INTEGER REFERENCES resume_versions(id), approved_hash TEXT,
        approved_by TEXT, approved_at TEXT, evidence TEXT, notes TEXT NOT NULL DEFAULT '',
        created_at TEXT NOT NULL, updated_at TEXT NOT NULL, UNIQUE (owner_id, job_id));
    INSERT INTO applications_new SELECT a.id, COALESCE(
        (SELECT u.id FROM audit_events e JOIN users u ON u.username = e.actor COLLATE NOCASE WHERE e.action='application.create' AND e.entity_id = CAST(a.id AS TEXT) ORDER BY e.id LIMIT 1),
        (SELECT u.id FROM users u WHERE u.username = a.approved_by COLLATE NOCASE), (SELECT COALESCE((SELECT min(id) FROM users WHERE role='admin'), (SELECT min(id) FROM users)))),
        a.job_id, a.state, a.resume_id, a.approved_hash, a.approved_by, a.approved_at, a.evidence, a.notes, a.created_at, a.updated_at
        FROM applications a WHERE (SELECT COALESCE((SELECT min(id) FROM users WHERE role='admin'), (SELECT min(id) FROM users))) IS NOT NULL;
    DROP TABLE applications;
    ALTER TABLE applications_new RENAME TO applications;
    CREATE TABLE user_settings (
        owner_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE, key TEXT NOT NULL, value TEXT NOT NULL,
        updated_at TEXT NOT NULL, updated_by TEXT, PRIMARY KEY (owner_id, key));
    INSERT INTO user_settings SELECT COALESCE((SELECT u.id FROM users u WHERE u.username = s.updated_by COLLATE NOCASE), (SELECT COALESCE((SELECT min(id) FROM users WHERE role='admin'), (SELECT min(id) FROM users)))), s.key, s.value, s.updated_at, s.updated_by
        FROM settings s WHERE s.key IN ('matching.prefs','profile.name','autopilot.config','outreach.daily_cap','outreach.seeded','outreach.mail_user')
        AND (SELECT COALESCE((SELECT min(id) FROM users WHERE role='admin'), (SELECT min(id) FROM users))) IS NOT NULL;
    DELETE FROM settings WHERE key IN ('matching.prefs','profile.name','autopilot.config','outreach.daily_cap','outreach.seeded','outreach.mail_user');
    UPDATE candidate_facts SET owner_id = COALESCE(
        (SELECT u.id FROM audit_events e JOIN users u ON u.username = e.actor COLLATE NOCASE
            WHERE e.entity='fact' AND e.action IN ('fact.add','fact.confirm','fact.propose') AND e.entity_id = CAST(candidate_facts.id AS TEXT) ORDER BY e.id LIMIT 1),
        (SELECT u.id FROM fact_evidence fe JOIN audit_events e ON e.action IN ('profile.import','profile.ai_import')
            AND e.entity_id <> '' AND (e.entity_id = fe.source OR e.entity_id = substr(fe.source, 1, 100))
            JOIN users u ON u.username = e.actor COLLATE NOCASE WHERE fe.fact_id = candidate_facts.id
            ORDER BY abs(julianday(e.at) - (SELECT julianday(f2.created_at) FROM candidate_facts f2 WHERE f2.id = fe.fact_id)) LIMIT 1),
        (SELECT u.id FROM users u WHERE u.username = candidate_facts.verified_by COLLATE NOCASE), (SELECT COALESCE((SELECT min(id) FROM users WHERE role='admin'), (SELECT min(id) FROM users))));
    UPDATE studio_builds SET owner_id = COALESCE((SELECT u.id FROM users u WHERE u.username = studio_builds.created_by COLLATE NOCASE), (SELECT COALESCE((SELECT min(id) FROM users WHERE role='admin'), (SELECT min(id) FROM users))));
    UPDATE resume_versions SET owner_id = COALESCE(
        (SELECT u.id FROM audit_events e JOIN users u ON u.username = e.actor COLLATE NOCASE WHERE e.action='resume.save' AND e.entity_id = CAST(resume_versions.id AS TEXT) ORDER BY e.id LIMIT 1),
        (SELECT b.owner_id FROM studio_versions v JOIN studio_builds b ON b.id = v.build_id WHERE v.resume_id = resume_versions.id LIMIT 1),
        (SELECT b.owner_id FROM studio_builds b WHERE b.resume_id = resume_versions.id LIMIT 1),
        (SELECT a.owner_id FROM applications a WHERE a.resume_id = resume_versions.id LIMIT 1), (SELECT COALESCE((SELECT min(id) FROM users WHERE role='admin'), (SELECT min(id) FROM users))));
    UPDATE cover_letters SET owner_id = COALESCE(
        (SELECT u.id FROM audit_events e JOIN users u ON u.username = e.actor COLLATE NOCASE WHERE e.action='cover_letter.save' AND e.entity_id = CAST(cover_letters.id AS TEXT) ORDER BY e.id LIMIT 1),
        (SELECT COALESCE((SELECT min(id) FROM users WHERE role='admin'), (SELECT min(id) FROM users))));
    UPDATE research_runs SET owner_id = COALESCE((SELECT u.id FROM users u WHERE u.username = research_runs.created_by COLLATE NOCASE), (SELECT COALESCE((SELECT min(id) FROM users WHERE role='admin'), (SELECT min(id) FROM users))));
    UPDATE contacts SET owner_id = (SELECT COALESCE((SELECT min(id) FROM users WHERE role='admin'), (SELECT min(id) FROM users)));
    UPDATE sequences SET owner_id = (SELECT COALESCE((SELECT min(id) FROM users WHERE role='admin'), (SELECT min(id) FROM users)));
    UPDATE chat_messages SET owner_id = (SELECT COALESCE((SELECT min(id) FROM users WHERE role='admin'), (SELECT min(id) FROM users)));
    UPDATE outreach SET owner_id = COALESCE((SELECT c.owner_id FROM contacts c WHERE c.id = outreach.contact_id), (SELECT COALESCE((SELECT min(id) FROM users WHERE role='admin'), (SELECT min(id) FROM users))));
    UPDATE enrichment_runs SET owner_id = COALESCE((SELECT c.owner_id FROM contacts c WHERE c.id = enrichment_runs.contact_id), (SELECT COALESCE((SELECT min(id) FROM users WHERE role='admin'), (SELECT min(id) FROM users))));
    DROP INDEX IF EXISTS idx_contacts_email;
    CREATE UNIQUE INDEX idx_contacts_email ON contacts(owner_id, lower(email)) WHERE email <> '';
    CREATE INDEX IF NOT EXISTS idx_candidate_facts_owner ON candidate_facts(owner_id);
    CREATE INDEX IF NOT EXISTS idx_resume_versions_owner ON resume_versions(owner_id);
    CREATE INDEX IF NOT EXISTS idx_cover_letters_owner ON cover_letters(owner_id);
    CREATE INDEX IF NOT EXISTS idx_contacts_owner ON contacts(owner_id);
    CREATE INDEX IF NOT EXISTS idx_enrichment_runs_owner ON enrichment_runs(owner_id);
    CREATE INDEX IF NOT EXISTS idx_research_runs_owner ON research_runs(owner_id);
    CREATE INDEX IF NOT EXISTS idx_sequences_owner ON sequences(owner_id);
    CREATE INDEX IF NOT EXISTS idx_outreach_owner ON outreach(owner_id);
    CREATE INDEX IF NOT EXISTS idx_chat_messages_owner ON chat_messages(owner_id);
    CREATE INDEX IF NOT EXISTS idx_studio_builds_owner ON studio_builds(owner_id);
    CREATE INDEX IF NOT EXISTS idx_job_scores_owner ON job_scores(owner_id);
    CREATE INDEX IF NOT EXISTS idx_applications_owner ON applications(owner_id);
    CREATE INDEX IF NOT EXISTS idx_user_settings_owner ON user_settings(owner_id);
    CREATE TRIGGER candidate_facts_owner_fill AFTER INSERT ON candidate_facts WHEN NEW.owner_id IS NULL BEGIN UPDATE candidate_facts SET owner_id = current_owner() WHERE rowid = NEW.rowid; END;
    CREATE TRIGGER resume_versions_owner_fill AFTER INSERT ON resume_versions WHEN NEW.owner_id IS NULL BEGIN UPDATE resume_versions SET owner_id = current_owner() WHERE rowid = NEW.rowid; END;
    CREATE TRIGGER cover_letters_owner_fill AFTER INSERT ON cover_letters WHEN NEW.owner_id IS NULL BEGIN UPDATE cover_letters SET owner_id = current_owner() WHERE rowid = NEW.rowid; END;
    CREATE TRIGGER contacts_owner_fill AFTER INSERT ON contacts WHEN NEW.owner_id IS NULL BEGIN UPDATE contacts SET owner_id = current_owner() WHERE rowid = NEW.rowid; END;
    CREATE TRIGGER enrichment_runs_owner_fill AFTER INSERT ON enrichment_runs WHEN NEW.owner_id IS NULL BEGIN UPDATE enrichment_runs SET owner_id = current_owner() WHERE rowid = NEW.rowid; END;
    CREATE TRIGGER research_runs_owner_fill AFTER INSERT ON research_runs WHEN NEW.owner_id IS NULL BEGIN UPDATE research_runs SET owner_id = current_owner() WHERE rowid = NEW.rowid; END;
    CREATE TRIGGER sequences_owner_fill AFTER INSERT ON sequences WHEN NEW.owner_id IS NULL BEGIN UPDATE sequences SET owner_id = current_owner() WHERE rowid = NEW.rowid; END;
    CREATE TRIGGER outreach_owner_fill AFTER INSERT ON outreach WHEN NEW.owner_id IS NULL BEGIN UPDATE outreach SET owner_id = current_owner() WHERE rowid = NEW.rowid; END;
    CREATE TRIGGER chat_messages_owner_fill AFTER INSERT ON chat_messages WHEN NEW.owner_id IS NULL BEGIN UPDATE chat_messages SET owner_id = current_owner() WHERE rowid = NEW.rowid; END;
    CREATE TRIGGER studio_builds_owner_fill AFTER INSERT ON studio_builds WHEN NEW.owner_id IS NULL BEGIN UPDATE studio_builds SET owner_id = current_owner() WHERE rowid = NEW.rowid; END;
    CREATE TRIGGER job_scores_owner_required BEFORE INSERT ON job_scores WHEN NEW.owner_id IS NULL BEGIN SELECT RAISE(ABORT, 'owner_id required'); END;
    CREATE TRIGGER applications_owner_required BEFORE INSERT ON applications WHEN NEW.owner_id IS NULL BEGIN SELECT RAISE(ABORT, 'owner_id required'); END;
    CREATE TRIGGER user_settings_owner_required BEFORE INSERT ON user_settings WHEN NEW.owner_id IS NULL BEGIN SELECT RAISE(ABORT, 'owner_id required'); END;
    CREATE TRIGGER candidate_facts_owner_lock BEFORE UPDATE OF owner_id ON candidate_facts WHEN OLD.owner_id IS NOT NULL AND NEW.owner_id IS NOT OLD.owner_id BEGIN SELECT RAISE(ABORT, 'owner_id cannot change'); END;
    CREATE TRIGGER resume_versions_owner_lock BEFORE UPDATE OF owner_id ON resume_versions WHEN OLD.owner_id IS NOT NULL AND NEW.owner_id IS NOT OLD.owner_id BEGIN SELECT RAISE(ABORT, 'owner_id cannot change'); END;
    CREATE TRIGGER cover_letters_owner_lock BEFORE UPDATE OF owner_id ON cover_letters WHEN OLD.owner_id IS NOT NULL AND NEW.owner_id IS NOT OLD.owner_id BEGIN SELECT RAISE(ABORT, 'owner_id cannot change'); END;
    CREATE TRIGGER contacts_owner_lock BEFORE UPDATE OF owner_id ON contacts WHEN OLD.owner_id IS NOT NULL AND NEW.owner_id IS NOT OLD.owner_id BEGIN SELECT RAISE(ABORT, 'owner_id cannot change'); END;
    CREATE TRIGGER enrichment_runs_owner_lock BEFORE UPDATE OF owner_id ON enrichment_runs WHEN OLD.owner_id IS NOT NULL AND NEW.owner_id IS NOT OLD.owner_id BEGIN SELECT RAISE(ABORT, 'owner_id cannot change'); END;
    CREATE TRIGGER research_runs_owner_lock BEFORE UPDATE OF owner_id ON research_runs WHEN OLD.owner_id IS NOT NULL AND NEW.owner_id IS NOT OLD.owner_id BEGIN SELECT RAISE(ABORT, 'owner_id cannot change'); END;
    CREATE TRIGGER sequences_owner_lock BEFORE UPDATE OF owner_id ON sequences WHEN OLD.owner_id IS NOT NULL AND NEW.owner_id IS NOT OLD.owner_id BEGIN SELECT RAISE(ABORT, 'owner_id cannot change'); END;
    CREATE TRIGGER outreach_owner_lock BEFORE UPDATE OF owner_id ON outreach WHEN OLD.owner_id IS NOT NULL AND NEW.owner_id IS NOT OLD.owner_id BEGIN SELECT RAISE(ABORT, 'owner_id cannot change'); END;
    CREATE TRIGGER chat_messages_owner_lock BEFORE UPDATE OF owner_id ON chat_messages WHEN OLD.owner_id IS NOT NULL AND NEW.owner_id IS NOT OLD.owner_id BEGIN SELECT RAISE(ABORT, 'owner_id cannot change'); END;
    CREATE TRIGGER studio_builds_owner_lock BEFORE UPDATE OF owner_id ON studio_builds WHEN OLD.owner_id IS NOT NULL AND NEW.owner_id IS NOT OLD.owner_id BEGIN SELECT RAISE(ABORT, 'owner_id cannot change'); END;
    CREATE TRIGGER job_scores_owner_lock BEFORE UPDATE OF owner_id ON job_scores WHEN OLD.owner_id IS NOT NULL AND NEW.owner_id IS NOT OLD.owner_id BEGIN SELECT RAISE(ABORT, 'owner_id cannot change'); END;
    CREATE TRIGGER applications_owner_lock BEFORE UPDATE OF owner_id ON applications WHEN OLD.owner_id IS NOT NULL AND NEW.owner_id IS NOT OLD.owner_id BEGIN SELECT RAISE(ABORT, 'owner_id cannot change'); END;
    CREATE TRIGGER user_settings_owner_lock BEFORE UPDATE OF owner_id ON user_settings WHEN OLD.owner_id IS NOT NULL AND NEW.owner_id IS NOT OLD.owner_id BEGIN SELECT RAISE(ABORT, 'owner_id cannot change'); END;
    """,
    """
    -- Source backoff/circuit breaker and cross-source job de-duplication (additive, existing rows keep NULL/0 defaults).
    ALTER TABLE job_sources ADD COLUMN fail_count INTEGER NOT NULL DEFAULT 0;
    ALTER TABLE job_sources ADD COLUMN next_run_at TEXT;
    ALTER TABLE jobs ADD COLUMN dedupe_key TEXT;
    CREATE INDEX IF NOT EXISTS idx_jobs_dedupe ON jobs(dedupe_key);
    CREATE INDEX IF NOT EXISTS idx_jobs_last_seen ON jobs(status, last_seen_at);
    """,
]


WAL_SIZE_LIMIT = 32 * 1024 * 1024  # truncate the WAL after checkpoints so it never keeps a large file on a small volume


def connect(path: Path | str, readonly: bool = False) -> sqlite3.Connection:
    if readonly:
        uri = Path(path).resolve().as_uri() + "?mode=ro"
        conn = sqlite3.connect(uri, uri=True, timeout=10, isolation_level=None)
    else:
        conn = sqlite3.connect(str(path), timeout=10, isolation_level=None)
        conn.execute("PRAGMA journal_mode=WAL")
        conn.execute(f"PRAGMA journal_size_limit={WAL_SIZE_LIMIT}")
    conn.row_factory = sqlite3.Row
    tenancy.register(conn)
    conn.execute("PRAGMA foreign_keys=ON")
    conn.execute("PRAGMA busy_timeout=10000")
    return conn


def migrate(path: Path | str) -> int:
    conn = connect(path)
    try:
        version = conn.execute("PRAGMA user_version").fetchone()[0]
        if version < len(MIGRATIONS):
            # A previously failed migration can leave a huge WAL behind; reclaim it before needing disk space again.
            conn.execute("PRAGMA wal_checkpoint(TRUNCATE)")
        # Table rebuilds need foreign keys off (SQLite's documented ALTER procedure); integrity is checked before commit.
        conn.execute("PRAGMA foreign_keys=OFF")
        for index, script in enumerate(MIGRATIONS[version:], start=version):
            conn.execute("BEGIN IMMEDIATE")
            try:
                before = _fk_violations(conn)
                for statement in _split(script):
                    conn.execute(statement)
                after = _fk_violations(conn)
                broken = {key: n - before.get(key, 0) for key, n in after.items() if n > before.get(key, 0)}
                if broken:
                    raise sqlite3.IntegrityError(f"migration {index + 1} broke foreign keys (table, parent): {broken}")
                conn.execute(f"PRAGMA user_version={index + 1}")
                conn.execute("COMMIT")
            except Exception as exc:
                if conn.in_transaction:
                    conn.execute("ROLLBACK")
                if isinstance(exc, sqlite3.OperationalError) and "full" in str(exc):
                    conn.execute("PRAGMA wal_checkpoint(TRUNCATE)")
                    raise RuntimeError(
                        f"migration {index + 1} needs more disk space next to {path}: the volume is full. "
                        "Increase the volume size or free space (CAREEROS_MAX_DB_MB lowers the job catalogue cap); nothing was changed.") from exc
                raise
        return conn.execute("PRAGMA user_version").fetchone()[0]
    finally:
        conn.close()


def _fk_violations(conn: sqlite3.Connection) -> dict[tuple[str, str], int]:
    """Count violations per (table, parent); rowids change when a table is rebuilt, so they cannot be compared."""
    counts: dict[tuple[str, str], int] = {}
    for row in conn.execute("PRAGMA foreign_key_check"):
        key = (row[0], row[2])
        counts[key] = counts.get(key, 0) + 1
    return counts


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
