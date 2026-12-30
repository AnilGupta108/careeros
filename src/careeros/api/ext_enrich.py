"""Routes for waterfall enrichment, email checks, the research agent and the optional Apollo key."""
from __future__ import annotations

import time
from collections import deque

from fastapi import Depends, FastAPI, HTTPException

from .. import enrich, research
from ..llm import LLMError

_calls: dict[str, deque] = {}


def _limit(kind: str, per_minute: int) -> None:
    now = time.monotonic()
    q = _calls.setdefault(kind, deque())
    while q and now - q[0] > 60:
        q.popleft()
    if len(q) >= per_minute:
        raise HTTPException(429, "too many requests; wait a minute and try again")
    q.append(now)


def register(app: FastAPI, ctx: dict) -> None:
    db, vault = ctx["db"], ctx["vault"]
    viewer, operator, admin = ctx["viewer"], ctx["operator"], ctx["admin"]

    @app.post("/api/enrich/email-check")
    def email_check(body: dict, s: dict = Depends(operator)) -> dict:
        _limit("check", 60)
        email = str(body.get("email") or "").strip()
        if not email:
            raise HTTPException(400, "email is required")
        return enrich.verify_email(email)

    @app.post("/api/enrich/waterfall")
    def waterfall(body: dict, s: dict = Depends(operator)) -> dict:
        _limit("waterfall", 10)
        try:
            return enrich.waterfall_contact(db, vault, int(body.get("contact_id") or 0), s["username"])
        except LookupError:
            raise HTTPException(404, "contact not found")

    @app.post("/api/enrich/find-email")
    def find_email(body: dict, s: dict = Depends(operator)) -> dict:
        _limit("waterfall", 10)
        name = str(body.get("name") or "").strip()[:200]
        domain = enrich.clean_domain(str(body.get("domain") or ""))
        if not name or not domain:
            raise HTTPException(400, "a name and a valid company domain are required")
        return enrich.find_email(db, vault, name, domain, str(body.get("company") or "")[:200])

    @app.post("/api/research")
    def research_run(body: dict, s: dict = Depends(operator)) -> dict:
        _limit("research", 6)
        urls = body.get("urls") or []
        if not isinstance(urls, list):
            raise HTTPException(400, "urls must be a list")
        try:
            return research.run_research(db, vault, str(body.get("subject") or ""), str(body.get("question") or ""),
                                         [str(u) for u in urls[:5]], int(body.get("max_pages") or 4), s["username"])
        except (ValueError, LLMError) as exc:
            raise HTTPException(400, str(exc)[:500])

    @app.get("/api/research")
    def research_list(s: dict = Depends(viewer)) -> dict:
        return {"runs": research.list_runs(db)}

    @app.get("/api/research/{run_id}")
    def research_get(run_id: int, s: dict = Depends(viewer)) -> dict:
        run = research.get_run(db, run_id)
        if not run:
            raise HTTPException(404, "research run not found")
        return run

    @app.get("/api/admin/apollo")
    def apollo_status(s: dict = Depends(admin)) -> dict:
        return {"configured": enrich.apollo_configured(vault)}

    @app.put("/api/admin/apollo")
    def apollo_save(body: dict, s: dict = Depends(admin)) -> dict:
        key = str(body.get("api_key") or "").strip()[:500]
        if not key:
            raise HTTPException(400, "api_key is required")
        vault.put(enrich.APOLLO_VAULT_NAME, "apollo", key, s["username"])
        return {"configured": True}
