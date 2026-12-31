from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone

from . import llm
from .db import Database
from . import tenancy
from .util import now_iso, parse_iso


def _table_exists(db: Database, name: str) -> bool:
    return bool(db.one("SELECT 1 FROM sqlite_master WHERE type='table' AND name=?", (name,)))


def _since(value: str | None) -> str | None:
    if not value:
        return None
    parsed = parse_iso(value)
    if parsed is None:
        raise ValueError("since must be an ISO-8601 datetime")
    return parsed.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.%fZ")


def _activity(db: Database, since: str | None) -> list[dict]:
    events: list[dict] = []
    clause, params = (" AND at>?", (since,)) if since else ("", ())
    for row in db.query("SELECT at,action,entity,entity_id FROM audit_events WHERE actor=(SELECT username FROM users WHERE id=current_owner())" + clause +
                        " ORDER BY at DESC,id DESC LIMIT 100", params):
        action = str(row["action"] or "activity").replace("_", " ").replace(".", " · ")[:100]
        ref = f"{row['entity']}:{row['entity_id']}" if row.get("entity") and row.get("entity_id") else None
        events.append({"at": row["at"], "kind": "audit", "summary": action, "ref": ref, "ok": True})

    worker_clause, worker_args = (" AND (created_at>? OR finished_at>?)", (since, since)) if since else ("", ())
    for row in db.query("SELECT id,kind,status,created_at,finished_at FROM worker_jobs WHERE 1=1" + worker_clause +
                        " ORDER BY COALESCE(finished_at,created_at) DESC,id DESC LIMIT 100", worker_args):
        if row.get("created_at") and (not since or row["created_at"] > since):
            events.append({"at": row["created_at"], "kind": "worker", "summary": f"Queued {str(row['kind'])[:60]}",
                           "ref": f"worker:{row['id']}", "ok": None})
        if row.get("finished_at") and (not since or row["finished_at"] > since):
            status = row["status"]
            events.append({"at": row["finished_at"], "kind": "worker",
                           "summary": f"Worker {str(row['kind'])[:60]} {status}", "ref": f"worker:{row['id']}",
                           "ok": status in ("done", "complete") if status else None})

    app_clause, app_args = (" AND e.at>?", (since,)) if since else ("", ())
    for row in db.query("SELECT e.id,e.application_id,e.at,e.from_state,e.to_state FROM application_events e "
                        "JOIN applications a ON a.id=e.application_id AND a.owner_id=current_owner() WHERE 1=1" + app_clause +
                        " ORDER BY e.at DESC,e.id DESC LIMIT 100", app_args):
        before = str(row.get("from_state") or "new").replace("_", " ").lower()
        after = str(row.get("to_state") or "updated").replace("_", " ").lower()
        events.append({"at": row["at"], "kind": "application", "summary": f"Application {before} → {after}",
                       "ref": f"application:{row['application_id']}", "ok": True})

    llm_clause, llm_args = (" WHERE at>?", (since,)) if since else ("", ())
    for row in db.query("SELECT at,purpose,provider_id,model,ok FROM llm_calls" + llm_clause +
                        " ORDER BY at DESC,id DESC LIMIT 100", llm_args):
        events.append({"at": row["at"], "kind": "ai", "summary": f"AI {str(row['purpose'])[:40]} · {str(row['model'])[:80]} "
                       + ("succeeded" if row["ok"] else "failed"), "ref": f"llm:{row['provider_id']}",
                       "ok": bool(row["ok"])})

    if _table_exists(db, "outreach"):
        out_clause, out_args = (" AND (created_at>? OR sent_at>? OR replied_at>?)", (since, since, since)) if since else ("", ())
        for row in db.query("SELECT id,status,created_at,sent_at,replied_at FROM outreach WHERE owner_id=current_owner()" + out_clause +
                            " ORDER BY COALESCE(replied_at,sent_at,created_at) DESC,id DESC LIMIT 100", out_args):
            status = str(row.get("status") or "")
            if row.get("replied_at") and (not since or row["replied_at"] > since):
                events.append({"at": row["replied_at"], "kind": "outreach", "summary": "Outreach reply recorded",
                               "ref": f"outreach:{row['id']}", "ok": True})
            elif row.get("sent_at") and (not since or row["sent_at"] > since):
                events.append({"at": row["sent_at"], "kind": "outreach", "summary": "Outreach marked sent",
                               "ref": f"outreach:{row['id']}", "ok": True})
            elif row.get("created_at") and (not since or row["created_at"] > since):
                events.append({"at": row["created_at"], "kind": "outreach", "summary": f"Outreach {status or 'created'}",
                               "ref": f"outreach:{row['id']}", "ok": None})

    events.sort(key=lambda e: (e["at"], e["kind"], e["ref"] or ""), reverse=True)
    return events[:50]


def _mail_expired(mail, vault, user_id: int) -> list[str]:
    expired = []
    if not mail:
        return expired
    try:
        for item in mail.status(user_id):
            provider = str(item.get("provider") or "")
            if not item.get("connected") or provider not in {"gmail", "microsoft"}:
                continue
            raw = vault.get(f"mail:{provider}:{user_id}") if vault else None
            try:
                token = json.loads(raw) if raw else {}
                expiry = float(token.get("expires_at", 0)) if isinstance(token, dict) else 0
            except (TypeError, ValueError, json.JSONDecodeError):
                expiry = 0
            if expiry and expiry <= datetime.now(timezone.utc).timestamp():
                expired.append(provider)
    except Exception:
        return expired
    return expired


def source_health(db: Database, limit: int = 50) -> dict:
    from .sync import CIRCUIT_THRESHOLD
    totals = db.one("SELECT COUNT(*) total, COALESCE(SUM(enabled),0) enabled, "
                    "COALESCE(SUM(enabled=1 AND last_status='error'),0) failing, "
                    "COALESCE(SUM(enabled=1 AND fail_count>=?),0) circuit_open FROM job_sources", (CIRCUIT_THRESHOLD,))
    failing = db.query("SELECT id, provider, tenant, company, last_run_at, last_error, fail_count, next_run_at FROM job_sources "
                       "WHERE enabled=1 AND last_status='error' ORDER BY fail_count DESC, last_run_at DESC LIMIT ?", (limit,))
    for row in failing:
        row["last_error"] = str(row.get("last_error") or "")[:240]
        row["circuit_open"] = (row.get("fail_count") or 0) >= CIRCUIT_THRESHOLD
    return {**totals, "failing_list": failing}


def usage(db: Database) -> dict:
    """Storage burn against the configured cap plus sweep cadence; real numbers only (no billing estimate)."""
    from .discovery.catalog import db_bytes, db_cap_bytes
    from .runtime import detect
    from .sync import get_config, parallel, sweep_seconds
    cfg = get_config(db)
    used, cap = db_bytes(db), db_cap_bytes(db.path)
    jobs = db.one("SELECT COUNT(*) n FROM jobs WHERE status!='closed'")["n"]
    return {"db_bytes": used, "db_cap_bytes": cap, "db_share": round(used / cap, 3) if cap else None,
            "active_jobs": jobs, "low_resource": detect().low_resource,
            "interval_seconds": cfg["interval_seconds"], "sweep_seconds": sweep_seconds(cfg["interval_seconds"]),
            "parallel_fetches": parallel()}


def live_status(db: Database, worker=None, vault=None, mail=None, linkedin=None, user_id: int | None = None,
                since: str | None = None) -> dict:
    """Return a bounded operational snapshot with a body- and secret-free activity stream."""
    bound_user = tenancy.owner_or_none()
    if bound_user is not None:
        user_id = bound_user
    since = _since(since)
    now = datetime.now(timezone.utc)
    today = now.strftime("%Y-%m-%d")
    counts = {row["status"]: row["n"] for row in db.query("SELECT status,COUNT(*) n FROM worker_jobs GROUP BY status")}
    if worker:
        try:
            worker_list = worker.status()
        except Exception:
            worker_list = []
        alive = bool(worker.is_alive())
        paused = bool(worker.paused)
        pause_info = getattr(worker, "pause_info", None) if paused else None
    else:
        worker_list, alive, paused, pause_info = [], False, False, None
    online = sum(1 for w in worker_list if w.get("alive"))
    week_ago = (now - timedelta(days=7)).strftime("%Y-%m-%dT%H:%M:%S.%fZ")
    failed = db.query("SELECT id,kind,status,attempts,last_error,COALESCE(finished_at,created_at) at FROM worker_jobs "
                      "WHERE status IN ('failed','dead') AND COALESCE(finished_at,created_at)>=? "
                      "ORDER BY COALESCE(finished_at,created_at) DESC,id DESC LIMIT 10", (week_ago,))
    recent_failed = [{"id": row["id"], "kind": str(row["kind"])[:60], "at": row["at"], "status": row["status"],
                      "attempts": row["attempts"], "error": str(row.get("last_error") or "")[:400], "retryable": True}
                     for row in failed]

    schedules = []
    for row in db.query("SELECT id,name,kind,interval_minutes,last_run_at,enabled FROM schedules ORDER BY id"):
        last = parse_iso(row.get("last_run_at"))
        next_run = (last + timedelta(minutes=max(0, int(row["interval_minutes"])))) if last else now
        schedules.append({**row, "next_run_at": next_run.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.%fZ")})
    sync_row = db.one("SELECT value,updated_at FROM settings WHERE key='sync.status'")
    try:
        last_sync = json.loads(sync_row["value"]) if sync_row else None
    except (TypeError, ValueError):
        last_sync = None

    funnel = {
        "discovered": db.one("SELECT COUNT(*) n FROM jobs WHERE status IN ('open','stale')")["n"],
        "matched": db.one("SELECT COUNT(*) n FROM job_scores sc JOIN jobs j ON j.id=sc.job_id AND sc.owner_id=current_owner() "
                           "WHERE j.status='open' AND sc.verdict IN ('strong','possible')")["n"],
        "prepared": db.one("SELECT COUNT(*) n FROM applications WHERE owner_id=current_owner() AND state IN ('DOCS_READY','AWAITING_APPROVAL','APPROVED',"
                           "'SUBMITTING','SUBMITTED_UNVERIFIED','SUBMITTED_VERIFIED','INTERVIEW','OFFER')")["n"],
        "awaiting_approval": db.one("SELECT COUNT(*) n FROM applications WHERE owner_id=current_owner() AND state='AWAITING_APPROVAL'")["n"],
        "submitted": db.one("SELECT COUNT(*) n FROM applications WHERE owner_id=current_owner() AND state IN ('SUBMITTED_UNVERIFIED','SUBMITTED_VERIFIED')")["n"],
        "interview": db.one("SELECT COUNT(*) n FROM applications WHERE owner_id=current_owner() AND UPPER(state) LIKE '%INTERVIEW%'")["n"],
        "offer": db.one("SELECT COUNT(*) n FROM applications WHERE owner_id=current_owner() AND UPPER(state) LIKE '%OFFER%'")["n"],
    }
    prepared_today = db.one("SELECT COUNT(DISTINCT e.application_id) n FROM application_events e "
                            "JOIN applications a ON a.id=e.application_id AND a.owner_id=current_owner() "
                            "WHERE e.to_state IN ('DOCS_READY','AWAITING_APPROVAL') AND substr(e.at,1,10)=?", (today,))["n"]
    emails_audit = db.one("SELECT COUNT(*) n FROM audit_events WHERE actor=(SELECT username FROM users WHERE id=current_owner()) "
                              "AND action='mail.send' AND substr(at,1,10)=?", (today,))["n"]
    outreach_sent = outreach_replies = 0
    if _table_exists(db, "outreach"):
        outreach_sent = db.one("SELECT COUNT(*) n FROM outreach WHERE owner_id=current_owner() AND sent_at IS NOT NULL AND substr(sent_at,1,10)=?", (today,))["n"]
        outreach_replies = db.one("SELECT COUNT(*) n FROM outreach WHERE owner_id=current_owner() AND replied_at IS NOT NULL AND substr(replied_at,1,10)=?", (today,))["n"]
    today_counts = {
        "jobs_found": db.one("SELECT COUNT(*) n FROM jobs WHERE substr(first_seen_at,1,10)=?", (today,))["n"],
        "prepared": prepared_today,
        "approvals_waiting": funnel["awaiting_approval"],
        "emails_sent": max(emails_audit, outreach_sent),
        "replies": outreach_replies,
    }

    try:
        public = llm.public_config(db, vault) if vault else {"chain": []}
        chain = [{k: entry.get(k) for k in ("id", "provider", "model", "enabled", "has_api_key", "cooldown", "paused_models")}
                 for entry in public.get("chain", [])]
    except Exception:
        chain = []
    last_call = db.one("SELECT at,purpose,provider_id,provider,model,ok FROM llm_calls ORDER BY id DESC LIMIT 1")
    ai_health = {"last_call": ({"at": last_call["at"], "purpose": last_call["purpose"],
                                "provider_id": last_call["provider_id"], "provider": last_call["provider"],
                                "model": last_call["model"], "ok": bool(last_call["ok"])} if last_call else None),
                 "providers": chain, "enabled": any(bool(item.get("enabled")) for item in chain),
                 "ready": any(bool(item.get("enabled")) and not item.get("cooldown") for item in chain)}

    attention = []
    if funnel["awaiting_approval"]:
        attention.append({"kind": "approval", "count": funnel["awaiting_approval"],
                          "summary": f"{funnel['awaiting_approval']} application(s) awaiting approval", "page": "inbox"})
    due = 0
    if _table_exists(db, "outreach"):
        due = db.one("SELECT COUNT(*) n FROM outreach WHERE owner_id=current_owner() AND due_at IS NOT NULL AND due_at<=? "
                     "AND status NOT IN ('sent','replied','cancelled','done','skipped')", (now_iso(),))["n"]
    if due:
        attention.append({"kind": "follow_up", "count": due, "summary": f"{due} follow-up(s) due", "page": "outreach"})
    if user_id is not None:
        for provider in _mail_expired(mail, vault, user_id):
            attention.append({"kind": "sign_in", "count": 1, "summary": f"{provider} sign-in has expired", "page": "mail"})
        try:
            li = linkedin.status(user_id) if linkedin else {}
        except Exception:
            li = {}
        if li.get("connected") and li.get("expired"):
            attention.append({"kind": "sign_in", "count": 1, "summary": "LinkedIn sign-in has expired", "page": "linkedin"})
    for row in db.query("SELECT id,provider,company FROM job_sources WHERE enabled=1 AND last_status='error' ORDER BY id LIMIT 20"):
        attention.append({"kind": "source", "count": 1,
                          "summary": f"{(row.get('company') or row['provider'])[:100]} source is failing", "page": "sources",
                          "ref": f"source:{row['id']}"})
    for entry in chain:
        paused = entry.get("paused_models") or {}
        if isinstance(paused, dict):
            for model, detail in list(paused.items())[:10]:
                attention.append({"kind": "llm_paused", "count": 1,
                                  "summary": f"AI model {str(model)[:80]} is paused", "page": "ai"})
        if entry.get("enabled") and entry.get("cooldown"):
            attention.append({"kind": "llm_paused", "count": 1,
                              "summary": f"AI provider {str(entry.get('id') or '')[:60]} is paused", "page": "ai"})

    sources = source_health(db)
    return {"generated_at": now_iso(), "since": since,
            "agent": {"alive": alive, "paused": paused, "pause": pause_info, "workers": worker_list,
                      "online": online, "total": len(worker_list)},
            "queue": {"depth": counts.get("queued", 0), "running": counts.get("running", 0),
                      "state": "paused" if paused else ("running" if counts.get("running") else ("idle" if alive else "offline")),
                      "failed_recent": recent_failed},
            "sources": sources, "usage": usage(db),
            "schedules": schedules,
            "sync": {"last_sweep": last_sync, "updated_at": sync_row.get("updated_at") if sync_row else None},
            "activity": _activity(db, since), "funnel": funnel, "today": today_counts,
            "ai": ai_health, "attention": attention}
