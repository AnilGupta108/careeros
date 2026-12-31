from __future__ import annotations

import json

from .applications import TransitionError, create_application, transition
from .db import Database
from .discovery.ingest import run_source
from .matching import LEVEL_CREDIT, SKILL_VOCAB, canon, job_terms, mentions, rescore_all
from .resume import render_text, save_resume, validate_resume
from . import tenancy

DEFAULT_CFG = {"min_score": 60, "max_per_run": 10, "auto_prepare": True, "max_active_per_company": 1}
ACTIVE_STATES = ("DOCS_READY", "AWAITING_APPROVAL", "APPROVED", "SUBMITTING", "NEEDS_USER", "SUBMITTED_UNVERIFIED")


def company_key(name: str | None) -> str:
    from .discovery.ingest import dedupe_key
    return dedupe_key(name, "", "").split("|")[0]


def busy_companies(db: Database) -> dict[str, int]:
    """Active applications per company, plus anything submitted in the last 24 hours (the per-company daily cap)."""
    from datetime import datetime, timedelta, timezone
    since = (datetime.now(timezone.utc) - timedelta(hours=24)).strftime("%Y-%m-%dT%H:%M:%S")
    counts: dict[str, int] = {}
    rows = db.query("SELECT j.company FROM applications a JOIN jobs j ON j.id=a.job_id WHERE a.owner_id=current_owner() AND "
                    f"(a.state IN ({','.join('?' * len(ACTIVE_STATES))}) OR (a.state='SUBMITTED_VERIFIED' AND a.updated_at>=?))",
                    (*ACTIVE_STATES, since))
    for row in rows:
        key = company_key(row["company"])
        if key:
            counts[key] = counts.get(key, 0) + 1
    return counts


class PrepareError(ValueError):
    pass


def get_cfg(db: Database) -> dict:
    return {**DEFAULT_CFG, **(tenancy.get_setting(db, "autopilot.config", {}) or {})}


def profile_name(db: Database) -> str:
    return tenancy.get_setting(db, "profile.name", "Your Name")


def coverage(db: Database, job: dict) -> dict:
    """Which skills the posting names, and which of them are backed by verified facts."""
    have = {canon(r["subject"]) for r in db.query("SELECT subject FROM candidate_facts WHERE owner_id=current_owner() AND kind='skill' AND status='verified'")}
    terms = job_terms(f"{job['title']}\n{job['description']}")
    covered = [t for t in terms if canon(t) in have]
    return {"required": terms, "covered": covered, "missing": [t for t in terms if t not in covered],
            "ratio": round(len(covered) / len(terms), 2) if terms else None}


def tailor(db: Database, job: dict) -> dict:
    """Select and order verified facts for a posting. Bullets are verbatim fact lines, so nothing is invented."""
    text = f"{job['title']}\n{job['description']}"
    facts = db.query("SELECT * FROM candidate_facts WHERE owner_id=current_owner() AND status='verified'")
    skills = [f for f in facts if f["kind"] == "skill"]
    matched = [f for f in skills if mentions(text, f["subject"])]
    credit = lambda f: -LEVEL_CREDIT.get(f["level"], 0.3)
    ordered = sorted(matched, key=credit) + sorted([f for f in skills if f not in matched], key=credit)
    lead = (sorted(matched, key=credit) or ordered)[:4]
    profile = profile_name(db)
    name_fact = next((f for f in facts if f["kind"] == "contact" and f["subject"] == f"Name: {profile}"), None)
    content: dict = {"headline": profile if name_fact else "Resume",
                     "headline_fact_ids": [name_fact["id"]] if name_fact else [],
                     "skills": [f["id"] for f in ordered[:16]], "sections": []}
    if lead:
        content["summary"] = {"text": "Most relevant to this role: " + ", ".join(f["subject"] for f in lead) + ".",
                              "fact_ids": [f["id"] for f in lead]}

    def relevance(f: dict) -> int:
        return sum(1 for f_ in matched if mentions(f"{f['subject']} {f['body']}", f_["subject"]))

    experiences = sorted((f for f in facts if f["kind"] == "experience"), key=lambda f: (-relevance(f), f["end_date"] is not None, f["end_date"] or ""))
    for f in experiences[:4]:
        lines = [l.strip() for l in f["body"].splitlines() if l.strip()] or [f["subject"]]
        lines.sort(key=lambda l: -sum(1 for m in matched if mentions(l, m["subject"])))
        content["sections"].append({"title": f["subject"], "bullets": [{"text": l, "fact_ids": [f["id"]]} for l in lines[:4]]})
    projects = sorted((f for f in facts if f["kind"] == "project"), key=lambda f: -relevance(f))
    if projects:
        content["sections"].append({"title": "Projects", "bullets": [
            {"text": f["subject"] + (": " + next((l.strip() for l in f["body"].splitlines() if l.strip() and not l.startswith("Technologies:")), "") if f["body"] else ""),
             "fact_ids": [f["id"]]} for f in projects[:3]]})
    edu = [f for f in facts if f["kind"] in ("education", "credential")]
    if edu:
        content["sections"].append({"title": "Education and credentials",
                                    "bullets": [{"text": f["subject"], "fact_ids": [f["id"]]} for f in edu[:4]]})
    return content


def prepare(db: Database, job_id: int, actor: str = "autopilot") -> dict:
    job = db.one("SELECT * FROM jobs WHERE id=?", (job_id,))
    if not job:
        raise PrepareError("job not found")
    if not db.one("SELECT 1 x FROM candidate_facts WHERE owner_id=current_owner() AND kind='skill' AND status='verified'"):
        raise PrepareError("verify at least one skill fact first (Profile > Facts)")
    app = create_application(db, job_id, actor)
    if app["state"] in ("APPROVED", "SUBMITTING", "SUBMITTED_UNVERIFIED", "SUBMITTED_VERIFIED", "WITHDRAWN", "NEEDS_USER"):
        raise PrepareError(f"application already in state {app['state']}")
    content = tailor(db, job)
    saved = save_resume(db, f"{job['title'][:80]} @ {job['company'][:60]}", content, job_id, actor)
    cov = coverage(db, job)
    if not saved["valid"]:
        return {"application_id": app["id"], "resume_id": saved["id"], "valid": False, "problems": saved["problems"], "coverage": cov}
    from .cover import save_cover_letter
    letter = save_cover_letter(db, job_id, actor)  # stored even if invalid; packs only surface letters that pass validation
    from .ai import ai_enabled, safe
    if letter["valid"] and ai_enabled(db):
        from . import ai
        from .cover import polish_cover_letter
        safe(polish_cover_letter, db, ai._vault, letter["id"], actor)  # best effort; failures keep the verified letter
    state = app["state"]
    try:
        if state == "AWAITING_APPROVAL":
            transition(db, app["id"], "DOCS_READY", actor, resume_id=saved["id"])
        else:
            if state == "DOCS_READY":
                transition(db, app["id"], "SHORTLISTED", actor)
            elif state in ("DISCOVERED", "SKIPPED", "FAILED"):
                transition(db, app["id"], "SHORTLISTED", actor)
            transition(db, app["id"], "DOCS_READY", actor, resume_id=saved["id"])
        transition(db, app["id"], "AWAITING_APPROVAL", actor, note="prepared; waiting for a human to approve")
    except TransitionError as exc:
        raise PrepareError(str(exc))
    return {"application_id": app["id"], "resume_id": saved["id"], "valid": True, "problems": [], "coverage": cov}


def discover_enabled(db: Database) -> dict:
    results = {}
    for s in db.query("SELECT id, provider, tenant FROM job_sources WHERE enabled=1"):
        try:
            results[f"{s['provider']}/{s['tenant']}"] = run_source(db, s["id"])
        except Exception as exc:
            results[f"{s['provider']}/{s['tenant']}"] = {"error": str(exc)}
    return results


def prepare_matches(db: Database, cfg: dict | None = None) -> dict:
    """Prepare approval-ready packs for the best unprepared matches, bounded by the autopilot limits."""
    cfg = cfg or get_cfg(db)
    prepared, failed = [], []
    if not cfg["auto_prepare"]:
        return {"prepared": prepared, "failed": failed}
    from .ai import enrich_candidates
    ai = enrich_candidates(db, cfg["max_per_run"] * 2)  # AI reads the best candidates first, then they are rescored
    if ai.get("analyzed"):
        rescore_all(db)
    cap = int(cfg.get("max_active_per_company") or 0)
    busy = busy_companies(db) if cap else {}
    rows = db.query("SELECT j.id, j.company FROM jobs j JOIN job_scores s ON s.job_id=j.id AND s.owner_id=current_owner() LEFT JOIN applications a ON a.job_id=j.id AND a.owner_id=current_owner() "
                    "WHERE j.status='open' AND a.id IS NULL AND s.verdict IN ('strong','possible') AND s.score>=? "
                    "ORDER BY s.score DESC LIMIT ?", (cfg["min_score"], cfg["max_per_run"] * (5 if cap else 1)))
    skipped_company = 0
    for row in rows:
        if len(prepared) + len(failed) >= cfg["max_per_run"]:
            break
        key = company_key(row["company"])
        if cap and key and busy.get(key, 0) >= cap:
            skipped_company += 1
            continue
        try:
            out = prepare(db, row["id"])
            (prepared if out["valid"] else failed).append(row["id"])
            if key:
                busy[key] = busy.get(key, 0) + 1
        except PrepareError as exc:
            failed.append(row["id"])
            if "verify at least one" in str(exc):
                break
    return {"prepared": prepared, "failed": failed, "ai": ai, "skipped_company_cap": skipped_company}


def autopilot(db: Database, payload: dict) -> dict:
    """Refresh shared sources once, then score and prepare within each user's workspace."""
    discovered = discover_enabled(db)
    current = tenancy.owner_or_none()
    user_ids = [current] if current is not None else tenancy.user_ids(db)
    users = {}
    for uid in user_ids:
        with tenancy.as_owner(uid):
            if not db.one("SELECT 1 FROM candidate_facts WHERE owner_id=current_owner() AND kind='skill' AND status='verified' LIMIT 1"):
                continue
            rescored = rescore_all(db)
            users[uid] = {"rescored": rescored, **prepare_matches(db)}
    if current is not None:
        return {"discovered": discovered, **users.get(current, {"rescored": 0, "prepared": [], "failed": []})}
    return {"discovered": discovered,
            "rescored": sum(result["rescored"] for result in users.values()),
            "prepared": sum(len(result.get("prepared", [])) for result in users.values()),
            "failed": sum(len(result.get("failed", [])) for result in users.values())}


_demand_cache: dict = {}


def insights(db: Database) -> dict:
    stamp = db.one("SELECT COUNT(*) n, COALESCE(MAX(last_seen_at),'') m FROM jobs WHERE status='open'")
    key = (stamp["n"], stamp["m"])
    if _demand_cache.get("key") != key:
        counts: dict[str, int] = {}
        for j in db.query("SELECT title, description FROM jobs WHERE status='open' LIMIT 3000"):
            for t in job_terms(f"{j['title']}\n{j['description']}"):
                counts[t] = counts.get(t, 0) + 1
        _demand_cache.update(key=key, counts=counts)
    have = {canon(r["subject"]) for r in db.query("SELECT subject FROM candidate_facts WHERE owner_id=current_owner() AND kind='skill' AND status='verified'")}
    top = sorted(_demand_cache["counts"].items(), key=lambda kv: -kv[1])[:16]
    return {
        "demand": [{"skill": k, "jobs": v, "have": canon(k) in have} for k, v in top],
        "gaps": [{"skill": k, "jobs": v} for k, v in sorted(_demand_cache["counts"].items(), key=lambda kv: -kv[1]) if canon(k) not in have][:8],
        "new_jobs": db.query("SELECT substr(first_seen_at,1,10) AS day, COUNT(*) n FROM jobs GROUP BY day ORDER BY day DESC LIMIT 14")[::-1],
        "verdicts": db.query("SELECT verdict, COUNT(*) n FROM job_scores WHERE owner_id=current_owner() GROUP BY verdict"),
        "providers": db.query("SELECT provider, COUNT(*) n FROM jobs WHERE status='open' GROUP BY provider ORDER BY n DESC"),
        "funnel": db.query("SELECT state, COUNT(*) n FROM applications WHERE owner_id=current_owner() GROUP BY state"),
    }


def apply_pack(db: Database, app_id: int) -> dict:
    app = db.one("SELECT * FROM applications WHERE owner_id=current_owner() AND id=?", (app_id,))
    if not app:
        raise PrepareError("application not found")
    job = db.one("SELECT title, company, location, url, apply_url, injection_flags FROM jobs WHERE id=?", (app["job_id"],))
    resume = db.one("SELECT id, content FROM resume_versions WHERE owner_id=current_owner() AND id=?", (app["resume_id"],)) if app["resume_id"] else None
    contacts = db.query("SELECT subject FROM candidate_facts WHERE owner_id=current_owner() AND kind='contact' AND status='verified' AND subject NOT LIKE 'Name: %'")
    content = json.loads(resume["content"]) if resume else None
    valid = bool(content) and validate_resume(db, content)["valid"]
    from .cover import render_cover_letter, validate_cover_letter
    from .llm import get_config as llm_config
    letter = db.one("SELECT id, content FROM cover_letters WHERE owner_id=current_owner() AND job_id=? ORDER BY id DESC LIMIT 1", (app["job_id"],))
    letter_content = json.loads(letter["content"]) if letter else None
    letter_ok = bool(letter_content) and validate_cover_letter(db, letter_content)["valid"]
    return {"application": app, "job": job, "name": profile_name(db), "contacts": [c["subject"] for c in contacts],
            "resume_id": resume["id"] if resume else None,
            "resume_valid": valid,
            "cover_letter_id": letter["id"] if letter_ok else None,
            "ai_enabled": llm_config(db)["enabled"],
            "cover_letter_text": render_cover_letter(letter_content) if letter_ok else "",
            "resume_text": render_text(db, content) if valid else "",
            "coverage": coverage(db, db.one("SELECT title, description FROM jobs WHERE id=?", (app["job_id"],)))}
