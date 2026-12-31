"""Routes for the contact book, sequences, outreach queue, AI SDR agent and reply assistant.

Sending is the only external action: it requires the operator role and ``confirm: true`` and is audited without
message content. Everything else produces drafts for review.
"""
from __future__ import annotations

import json

from fastapi import Depends, FastAPI, HTTPException, Query

from .. import outreach
from ..mail import MailError


def register(app: FastAPI, ctx: dict) -> None:
    db, vault, mail = ctx["db"], ctx["vault"], ctx["mail"]
    viewer, operator = ctx["viewer"], ctx["operator"]
    outreach.configure(mail, vault)
    for w in getattr(ctx.get("worker"), "workers", []) or []:  # make the follow-up job kind runnable without editing make_handlers
        w.handlers.setdefault("outreach_followups", outreach.check_followups)

    def guard(fn, *args, **kwargs):
        from ..llm import LLMError
        try:
            return fn(*args, **kwargs)
        except LookupError as exc:
            raise HTTPException(404, str(exc.args[0] if exc.args else "not found")[:300])
        except outreach.OutreachBlocked as exc:
            raise HTTPException(409, str(exc)[:300])
        except (ValueError, LLMError) as exc:
            raise HTTPException(400, str(exc)[:500])
        except MailError as exc:
            raise HTTPException(getattr(exc, "status_code", 400), str(exc)[:500])

    # ---------- contacts ----------
    @app.get("/api/contacts")
    def contacts_list(q: str = Query(default="", max_length=100), company: str = Query(default="", max_length=200),
                      title: str = Query(default="", max_length=100), status: str = Query(default="", max_length=30),
                      limit: int = Query(default=100, ge=1, le=500), offset: int = Query(default=0, ge=0),
                      s: dict = Depends(viewer)) -> dict:
        return outreach.list_contacts(db, q, company, title, status, limit, offset)

    @app.get("/api/contacts/companies")
    def contacts_companies(s: dict = Depends(viewer)) -> dict:
        return {"companies": outreach.company_groups(db)}

    @app.get("/api/contacts/suggestions")
    def contacts_suggestions(min_score: float = Query(default=60, ge=0, le=100), s: dict = Depends(viewer)) -> dict:
        return {"companies": outreach.suggest_from_jobs(db, min_score)}

    @app.post("/api/contacts/suggestions/mail")
    def contacts_suggestions_mail(body: dict, s: dict = Depends(operator)) -> dict:
        return {"senders": guard(outreach.suggest_from_mail, db, mail, str(body.get("provider") or ""), s["id"])}

    @app.post("/api/contacts/import")
    def contacts_import(body: dict, s: dict = Depends(operator)) -> dict:
        out = guard(outreach.import_csv, db, str(body.get("csv") or ""))
        db.audit(s["username"], "contacts.import", "contacts", "", json.dumps({"created": out["created"]}))
        return out

    @app.post("/api/contacts")
    def contacts_create(body: dict, s: dict = Depends(operator)) -> dict:
        try:
            return outreach.create_contact(db, {**body, "source": body.get("source") or "manual"})
        except ValueError as exc:
            raise HTTPException(409 if "already exists" in str(exc) else 400, str(exc)[:300])

    @app.get("/api/contacts/{contact_id}")
    def contacts_get(contact_id: int, s: dict = Depends(viewer)) -> dict:
        return {**guard(outreach.get_contact, db, contact_id),
                "outreach": outreach.list_outreach(db, contact_id=contact_id, limit=50)}

    @app.patch("/api/contacts/{contact_id}")
    def contacts_update(contact_id: int, body: dict, s: dict = Depends(operator)) -> dict:
        out = guard(outreach.update_contact, db, contact_id, body)
        if "do_not_contact" in body:
            db.audit(s["username"], "contacts.do_not_contact", "contact", contact_id, json.dumps({"value": bool(body["do_not_contact"])}))
        return out

    @app.delete("/api/contacts/{contact_id}")
    def contacts_delete(contact_id: int, s: dict = Depends(operator)) -> dict:
        guard(outreach.delete_contact, db, contact_id)
        return {"ok": True}

    # ---------- sequences ----------
    @app.get("/api/sequences")
    def sequences_list(s: dict = Depends(viewer)) -> dict:
        return {"sequences": outreach.list_sequences(db)}

    @app.post("/api/sequences")
    def sequences_create(body: dict, s: dict = Depends(operator)) -> dict:
        return guard(outreach.save_sequence, db, body)

    @app.put("/api/sequences/{sequence_id}")
    def sequences_update(sequence_id: int, body: dict, s: dict = Depends(operator)) -> dict:
        return guard(outreach.save_sequence, db, body, sequence_id)

    @app.delete("/api/sequences/{sequence_id}")
    def sequences_delete(sequence_id: int, s: dict = Depends(operator)) -> dict:
        guard(outreach.delete_sequence, db, sequence_id)
        return {"ok": True}

    # ---------- outreach queue ----------
    @app.get("/api/outreach")
    def outreach_list(status: str = Query(default="", max_length=30), contact_id: int | None = None,
                      job_id: int | None = None, limit: int = Query(default=200, ge=1, le=500),
                      s: dict = Depends(viewer)) -> dict:
        return {"items": outreach.list_outreach(db, status, contact_id, job_id, limit), "stats": outreach.stats(db)}

    @app.get("/api/outreach/stats")
    def outreach_stats(s: dict = Depends(viewer)) -> dict:
        return outreach.stats(db)

    @app.put("/api/outreach/settings")
    def outreach_settings(body: dict, s: dict = Depends(operator)) -> dict:
        try:
            cap = int(body.get("daily_cap"))
        except (TypeError, ValueError):
            raise HTTPException(400, "daily_cap must be a whole number")
        guard(outreach.set_daily_cap, db, cap, s["username"])
        return outreach.stats(db)

    @app.get("/api/outreach/suppression")
    def outreach_suppression(s: dict = Depends(viewer)) -> dict:
        return {"entries": outreach.get_suppression(db)}

    @app.put("/api/outreach/suppression")
    def outreach_suppression_put(body: dict, s: dict = Depends(operator)) -> dict:
        entries = guard(outreach.set_suppression, db, body.get("entries", []), s["username"])
        db.audit(s["username"], "outreach.suppression", "settings", "", json.dumps({"count": len(entries)}))
        return {"entries": entries}

    @app.post("/api/outreach/start")
    def outreach_start(body: dict, s: dict = Depends(operator)) -> dict:
        try:
            cid, sid = int(body.get("contact_id")), int(body.get("sequence_id"))
            job_id = int(body["job_id"]) if body.get("job_id") else None
        except (TypeError, ValueError):
            raise HTTPException(400, "contact_id and sequence_id are required numbers")
        return guard(outreach.start_sequence, db, vault, cid, sid, job_id, str(body.get("provider") or ""),
                     str(body.get("research") or ""))

    @app.post("/api/outreach/check-replies")
    def outreach_check_replies(body: dict | None = None, s: dict = Depends(operator)) -> dict:
        provider = str((body or {}).get("provider") or "") or None
        replies = guard(outreach.check_replies, db, mail, s["id"], provider, s["username"])
        drafted = outreach.draft_due_followups(db, vault) if not (replies["errors"] and not replies["checked"] - len(replies["errors"]) > 0) else {"drafted": [], "errors": []}
        outreach._put_setting(db, "outreach.mail_user", s["id"], s["username"])
        db.audit(s["username"], "outreach.check_replies", "outreach", "",
                 json.dumps({"replied": len(replies["replied"]), "bounced": len(replies["bounced"]), "drafted": len(drafted["drafted"])}))
        return {**replies, "drafted": drafted["drafted"], "draft_errors": drafted["errors"], "stats": outreach.stats(db)}

    @app.post("/api/outreach/agent")
    def outreach_agent(body: dict, s: dict = Depends(operator)) -> dict:
        try:
            job_id = int(body.get("job_id"))
            max_contacts = int(body.get("max_contacts") or 3)
            sequence_id = int(body["sequence_id"]) if body.get("sequence_id") else None
        except (TypeError, ValueError):
            raise HTTPException(400, "job_id is required")
        if not 1 <= max_contacts <= 5:
            raise HTTPException(400, "max_contacts must be between 1 and 5")
        out = guard(outreach.run_agent, db, vault, job_id, str(body.get("provider") or ""), sequence_id, max_contacts,
                    str(body.get("research") or ""))
        db.audit(s["username"], "outreach.agent", "job", job_id, json.dumps({"drafts": len(out["drafts"])}))
        return out

    @app.patch("/api/outreach/{oid}")
    def outreach_edit(oid: int, body: dict, s: dict = Depends(operator)) -> dict:
        return guard(outreach.update_draft, db, oid, body.get("subject"), body.get("body"))

    @app.post("/api/outreach/{oid}/stop")
    def outreach_stop(oid: int, s: dict = Depends(operator)) -> dict:
        out = guard(outreach.stop_outreach, db, oid)
        db.audit(s["username"], "outreach.stop", "outreach", oid)
        return out

    @app.post("/api/outreach/{oid}/send")
    def outreach_send(oid: int, body: dict, s: dict = Depends(operator)) -> dict:
        if body.get("confirm") is not True:
            raise HTTPException(400, "review the message and confirm before CareerOS sends it")
        out = guard(outreach.send_outreach, db, mail, s["id"], oid, s["username"], body.get("accept_unverified") is True)
        outreach.ensure_schedule(db)
        db.audit(s["username"], "outreach.send", "outreach", oid,
                 json.dumps({"contact_id": out["contact_id"], "step": out["step_index"],
                             "unverified_accepted": body.get("accept_unverified") is True}))
        return {**out, "stats": outreach.stats(db)}

    @app.post("/api/outreach/{oid}/reply-draft")
    def outreach_reply_draft(oid: int, body: dict | None = None, s: dict = Depends(operator)) -> dict:
        return guard(outreach.reply_draft, db, vault, mail, s["id"], oid, str((body or {}).get("message_id") or ""))
