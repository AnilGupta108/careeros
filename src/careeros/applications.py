from __future__ import annotations

import json

from .db import Database
from .util import now_iso, sha256_text
from . import tenancy

STATES = ["DISCOVERED", "SHORTLISTED", "DOCS_READY", "AWAITING_APPROVAL", "APPROVED", "SUBMITTING",
          "SUBMITTED_UNVERIFIED", "SUBMITTED_VERIFIED", "NEEDS_USER", "FAILED", "WITHDRAWN", "SKIPPED"]

TRANSITIONS: dict[str, set[str]] = {
    "DISCOVERED": {"SHORTLISTED", "SKIPPED"},
    "SHORTLISTED": {"DOCS_READY", "SKIPPED", "WITHDRAWN"},
    "DOCS_READY": {"AWAITING_APPROVAL", "SHORTLISTED", "SKIPPED", "WITHDRAWN"},
    "AWAITING_APPROVAL": {"APPROVED", "DOCS_READY", "SKIPPED", "WITHDRAWN"},
    "APPROVED": {"SUBMITTING", "AWAITING_APPROVAL", "WITHDRAWN"},
    "SUBMITTING": {"SUBMITTED_UNVERIFIED", "NEEDS_USER", "FAILED"},
    "SUBMITTED_UNVERIFIED": {"SUBMITTED_VERIFIED", "FAILED"},
    "NEEDS_USER": {"AWAITING_APPROVAL", "FAILED", "WITHDRAWN"},
    "FAILED": {"SHORTLISTED", "WITHDRAWN"},
    "SUBMITTED_VERIFIED": set(), "WITHDRAWN": set(), "SKIPPED": {"SHORTLISTED"},
}


class TransitionError(ValueError):
    pass


def payload_hash(job: dict, resume: dict) -> str:
    """Hash of exactly what the user approves: the job posting identity and the resume content."""
    return sha256_text(json.dumps({"job": [job["provider"], job["tenant"], job["external_id"], job["apply_url"]],
                                   "resume": resume["content_hash"]}, sort_keys=True))


def create_application(db: Database, job_id: int, actor: str) -> dict:
    if not db.one("SELECT id FROM jobs WHERE id=?", (job_id,)):
        raise TransitionError("job not found")
    existing = db.one("SELECT * FROM applications WHERE owner_id=current_owner() AND job_id=?", (job_id,))
    if existing:
        return existing
    now = now_iso()
    with db.tx() as conn:
        aid = conn.execute("INSERT INTO applications (owner_id, job_id, state, created_at, updated_at) VALUES (current_owner(),?,?,?,?)",
                           (job_id, "DISCOVERED", now, now)).lastrowid
        conn.execute("INSERT INTO application_events (application_id, at, actor, from_state, to_state) VALUES (?,?,?,?,?)",
                     (aid, now, actor, None, "DISCOVERED"))
        db.audit(actor, "application.create", "application", aid, conn=conn)
    return db.one("SELECT * FROM applications WHERE owner_id=current_owner() AND id=?", (aid,))


def transition(db: Database, app_id: int, to: str, actor: str, note: str = "", resume_id: int | None = None,
               evidence: str | None = None, is_human: bool = True) -> dict:
    """Move an application through the state machine, enforcing approval and verification gates."""
    with db.tx() as conn:
        app = conn.execute("SELECT * FROM applications WHERE owner_id=current_owner() AND id=?", (app_id,)).fetchone()
        if app is None:
            raise TransitionError("application not found")
        app = dict(app)
        frm = app["state"]
        if to not in TRANSITIONS.get(frm, set()):
            raise TransitionError(f"{frm} -> {to} is not allowed")
        job = dict(conn.execute("SELECT * FROM jobs WHERE id=?", (app["job_id"],)).fetchone())
        updates: dict = {"state": to, "updated_at": now_iso()}
        if resume_id is not None:
            updates["resume_id"] = resume_id
        rid = updates.get("resume_id", app["resume_id"])
        if resume_id is not None and conn.execute(
                "SELECT 1 FROM resume_versions WHERE owner_id=current_owner() AND id=?", (resume_id,)).fetchone() is None:
            raise TransitionError("resume not found")

        if to in ("DOCS_READY", "AWAITING_APPROVAL", "APPROVED", "SUBMITTING") or (to == "SUBMITTED_UNVERIFIED"):
            resume = conn.execute("SELECT * FROM resume_versions WHERE owner_id=current_owner() AND id=?", (rid,)).fetchone() if rid else None
            if to == "DOCS_READY" and (resume is None or not resume["valid"]):
                raise TransitionError("a resume that passes fact validation is required")
            if to in ("AWAITING_APPROVAL", "APPROVED", "SUBMITTING") and (resume is None or not resume["valid"]):
                raise TransitionError("a validated resume is required")
            if to == "APPROVED":
                if not is_human:
                    raise TransitionError("approval must come from a signed-in human")
                updates.update(approved_hash=payload_hash(job, dict(resume)), approved_by=actor, approved_at=now_iso())
            if to == "SUBMITTING":
                if not app["approved_hash"] or app["approved_hash"] != payload_hash(job, dict(resume)):
                    raise TransitionError("approval is missing or no longer matches the job and resume")
        if to == "AWAITING_APPROVAL" and frm != "AWAITING_APPROVAL":
            updates.update(approved_hash=None, approved_by=None, approved_at=None)
        if to == "SUBMITTED_VERIFIED":
            if not (evidence or "").strip():
                raise TransitionError("verification requires evidence (receipt text, confirmation URL or email)")
            updates["evidence"] = evidence
        if to == "SUBMITTED_UNVERIFIED" and evidence:
            updates["evidence"] = evidence

        sets = ", ".join(f"{k}=?" for k in updates)
        conn.execute(f"UPDATE applications SET {sets} WHERE owner_id=current_owner() AND id=?", (*updates.values(), app_id))
        conn.execute("INSERT INTO application_events (application_id, at, actor, from_state, to_state, note) VALUES (?,?,?,?,?,?)",
                     (app_id, now_iso(), actor, frm, to, note))
        db.audit(actor, "application.transition", "application", app_id, json.dumps({"from": frm, "to": to}), conn)
    return db.one("SELECT * FROM applications WHERE owner_id=current_owner() AND id=?", (app_id,))
