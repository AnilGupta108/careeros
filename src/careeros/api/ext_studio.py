"""Resume Studio routes: build, score, suggestions/apply, edit, versions, previews and downloads."""
from __future__ import annotations

from urllib.parse import quote

from fastapi import Depends, FastAPI, HTTPException, Query
from fastapi.responses import Response

from .. import resume_render as rr
from .. import studio
from ..matching import rescore_all
from ..studio import StudioError


def _int_or_none(value) -> int | None:
    try:
        return int(value) if value not in (None, "", 0, "0") else None
    except (TypeError, ValueError):
        raise HTTPException(400, "job_id must be a number")


def register(app: FastAPI, ctx: dict) -> None:
    db = ctx["db"]
    viewer, operator, admin = ctx["viewer"], ctx["operator"], ctx["admin"]

    def run(fn, *args, **kwargs):
        try:
            return fn(*args, **kwargs)
        except StudioError as exc:
            raise HTTPException(exc.status, exc.message)

    def file_response(data: bytes, media: str, filename: str, inline: bool) -> Response:
        disposition = "inline" if inline else "attachment"
        return Response(data, media_type=media, headers={
            "Content-Disposition": f"{disposition}; filename=\"{filename}\"; filename*=UTF-8''{quote(filename)}"})

    @app.get("/api/studio/plan")
    def get_plan(s: dict = Depends(viewer)) -> dict:
        return studio.plan_info(db, s)

    @app.put("/api/studio/plan")
    def put_plan(body: dict, s: dict = Depends(admin)) -> dict:
        return run(studio.set_plan, db, str(body.get("username") or ""), str(body.get("plan") or ""), s["username"])

    @app.get("/api/studio/plans")
    def list_plans(s: dict = Depends(admin)) -> dict:
        users = db.query("SELECT u.username, u.role, p.plan FROM users u LEFT JOIN studio_plans p ON p.username=u.username ORDER BY u.username")
        for u in users:
            u["effective"] = studio.plan_name(db, {"username": u["username"], "role": u["role"]})
        return {"users": users, "plans": studio.PLANS}

    @app.get("/api/studio/templates")
    def templates(s: dict = Depends(viewer)) -> list:
        return [{**t, "locked": not studio.template_allowed(db, s, t["id"])} for t in rr.template_list()]

    @app.get("/api/studio/templates/{tid}/sample.pdf")
    def template_sample(tid: str, s: dict = Depends(viewer)) -> Response:
        if tid not in rr.TEMPLATES:
            raise HTTPException(404, "unknown template")
        return file_response(rr.render_pdf(rr.SAMPLE_CONTENT_LAYOUT, tid, title="Template sample"), "application/pdf",
                             f"sample_{tid}.pdf", True)

    @app.post("/api/studio/build")
    def build(body: dict, s: dict = Depends(operator)) -> dict:
        return run(studio.build, db, s, _int_or_none(body.get("job_id")), str(body.get("template") or "jake"),
                   bool(body.get("ai_polish")))

    @app.post("/api/studio/bulk")
    def bulk(body: dict, s: dict = Depends(operator)) -> dict:
        try:
            count = int(body.get("count") or 5)
        except (TypeError, ValueError):
            raise HTTPException(400, "count must be a number")
        return run(studio.bulk, db, s, str(body.get("template") or "jake"), count)

    @app.get("/api/studio/builds")
    def builds(q: str = Query("", max_length=100), s: dict = Depends(viewer)) -> list:
        return studio.list_builds(db, q)

    @app.get("/api/studio/builds/{bid}")
    def build_detail(bid: int, s: dict = Depends(viewer)) -> dict:
        return run(studio.detail, db, bid, s)

    @app.put("/api/studio/builds/{bid}")
    def build_edit(bid: int, body: dict, s: dict = Depends(operator)) -> dict:
        return run(studio.edit, db, s, bid, body)

    @app.delete("/api/studio/builds/{bid}")
    def build_delete(bid: int, s: dict = Depends(operator)) -> dict:
        run(studio.delete, db, bid, s["username"])
        return {"ok": True}

    @app.post("/api/studio/builds/{bid}/duplicate")
    def build_duplicate(bid: int, body: dict, s: dict = Depends(operator)) -> dict:
        return run(studio.duplicate, db, s, bid, _int_or_none(body.get("job_id")))

    @app.post("/api/studio/builds/{bid}/score")
    def build_score(bid: int, body: dict, s: dict = Depends(viewer)) -> dict:
        return run(studio.rescore, db, bid, body.get("template"))

    @app.post("/api/studio/builds/{bid}/apply")
    def build_apply(bid: int, body: dict, s: dict = Depends(operator)) -> dict:
        ids = body.get("suggestion_ids")
        if not isinstance(ids, list):
            raise HTTPException(400, "suggestion_ids must be a list")
        return run(studio.apply, db, s, bid, ids)

    @app.get("/api/studio/builds/{bid}/optimize")
    def build_optimise_preview(bid: int, s: dict = Depends(viewer)) -> dict:
        return run(studio.optimise_preview, db, s, bid)

    @app.post("/api/studio/builds/{bid}/optimize")
    def build_optimise(bid: int, body: dict, s: dict = Depends(operator)) -> dict:
        confirm = body.get("confirm_skills") or []
        if not isinstance(confirm, list) or not all(isinstance(t, str) for t in confirm):
            raise HTTPException(400, "confirm_skills must be a list of skill names")
        if confirm and body.get("attest") is not True:
            raise HTTPException(400, "confirm that you really have these skills before they are added")
        result = run(studio.optimise, db, s, bid, confirm)
        if result["confirmed"]:
            rescore_all(db)
        return result

    @app.post("/api/studio/builds/{bid}/revert/{version}")
    def build_revert(bid: int, version: int, s: dict = Depends(operator)) -> dict:
        return run(studio.revert, db, s, bid, version)

    @app.get("/api/studio/builds/{bid}/versions")
    def build_versions(bid: int, s: dict = Depends(viewer)) -> list:
        run(studio._build_row, db, bid)
        return studio._versions(db, bid)

    @app.get("/api/studio/builds/{bid}/compare")
    def build_compare(bid: int, a: int, b: int, s: dict = Depends(viewer)) -> dict:
        return run(studio.compare, db, s, bid, a, b)

    @app.get("/api/studio/builds/{bid}/recruiter-view")
    def build_recruiter(bid: int, template: str = "", s: dict = Depends(viewer)) -> dict:
        return run(studio.recruiter, db, s, bid, template or None)

    @app.get("/api/studio/builds/{bid}/file/{fmt}")
    def build_file(bid: int, fmt: str, inline: int = 0, template: str = "", s: dict = Depends(viewer)) -> Response:
        data, media, filename = run(studio.render_file, db, s, bid, fmt, template or None)
        return file_response(data, media, filename, bool(inline) and fmt == "pdf")

    @app.get("/api/studio/builds/{bid}/bundle.zip")
    def build_bundle(bid: int, s: dict = Depends(viewer)) -> Response:
        data, filename = run(studio.bundle, db, s, bid)
        return file_response(data, "application/zip", filename, False)

    @app.get("/api/studio/builds/{bid}/cover.pdf")
    def build_cover(bid: int, inline: int = 0, s: dict = Depends(operator)) -> Response:
        data, filename = run(studio.cover_pdf, db, s, bid)
        return file_response(data, "application/pdf", filename, bool(inline))

    @app.post("/api/studio/score-text")
    def score_text(body: dict, s: dict = Depends(viewer)) -> dict:
        return run(studio.score_text, db, _int_or_none(body.get("job_id")), str(body.get("text") or ""))

    @app.post("/api/studio/facts/propose")
    def propose(body: dict, s: dict = Depends(operator)) -> dict:
        return run(studio.propose_fact, db, str(body.get("subject") or ""), _int_or_none(body.get("job_id")), s["username"])

    @app.get("/api/studio/jobs")
    def studio_jobs(q: str = Query("", max_length=100), s: dict = Depends(viewer)) -> list:
        like = f"%{q.strip()}%"
        return db.query("SELECT j.id, j.title, j.company, j.location, s.score FROM jobs j LEFT JOIN job_scores s ON s.job_id=j.id AND s.owner_id=current_owner() "
                        "WHERE j.status='open' AND (j.title LIKE ? OR j.company LIKE ?) ORDER BY COALESCE(s.score, -1) DESC, j.id DESC LIMIT 50",
                        (like, like))
