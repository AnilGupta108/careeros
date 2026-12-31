from __future__ import annotations

from fastapi import Depends, FastAPI, HTTPException, Query

from .. import copilot, status
from ..llm import LLMError


def register(app: FastAPI, ctx: dict) -> None:
    db, vault = ctx["db"], ctx["vault"]
    viewer, operator = ctx["viewer"], ctx["operator"]

    @app.get("/api/copilot/history")
    def copilot_history(thread: str = Query(default="default", max_length=100), limit: int = Query(default=100, ge=1, le=200),
                        s: dict = Depends(viewer)) -> dict:
        return copilot.history(db, thread, limit)

    @app.delete("/api/copilot/history")
    def copilot_history_delete(thread: str = Query(default="default", max_length=100), confirm: bool = False,
                               s: dict = Depends(operator)) -> dict:
        if confirm is not True:
            raise HTTPException(400, "confirm before deleting chat history")
        return copilot.clear_history(db, thread)

    @app.post("/api/copilot/chat")
    def copilot_chat(body: dict, s: dict = Depends(operator)) -> dict:
        try:
            return copilot.chat(db, vault, body.get("message", ""), body.get("thread", "default"))
        except LLMError as exc:
            raise HTTPException(503, str(exc)[:300])
        except ValueError as exc:
            raise HTTPException(400, str(exc)[:300])

    @app.post("/api/copilot/tailor/live")
    def tailor_live(body: dict, s: dict = Depends(operator)) -> dict:
        try:
            job_id = int(body.get("job_id"))
            base = body.get("base_resume")
            if base is not None and not isinstance(base, dict):
                raise ValueError("base_resume must be an object")
            return copilot.tailor_live(db, vault, job_id, body.get("instruction", ""), base)
        except (TypeError, ValueError) as exc:
            raise HTTPException(400, str(exc)[:500])

    @app.post("/api/copilot/tailor/save")
    def tailor_save(body: dict, s: dict = Depends(operator)) -> dict:
        if body.get("confirm") is not True:
            raise HTTPException(400, "review the resume and confirm before saving a version")
        if not isinstance(body.get("content"), dict):
            raise HTTPException(400, "content must be a resume object")
        try:
            return copilot.save_tailored(db, int(body.get("job_id")), str(body.get("title") or "Tailored resume"),
                                         body["content"], s["username"])
        except ValueError as exc:
            detail = str(exc)
            if detail.startswith("["):
                raise HTTPException(422, {"message": "resume failed fact validation", "problems": detail})
            raise HTTPException(400, detail[:500])

    @app.get("/api/status/live")
    def status_live(since: str | None = Query(default=None, max_length=64), s: dict = Depends(viewer)) -> dict:
        try:
            return status.live_status(db, worker=ctx.get("worker"), vault=vault, mail=ctx.get("mail"),
                                      linkedin=ctx.get("linkedin"), user_id=s.get("owner_id", s["id"]), since=since)
        except ValueError as exc:
            raise HTTPException(400, str(exc))
