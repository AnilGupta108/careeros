from __future__ import annotations

import csv
import io
import json
import mimetypes
import os
import shutil
import sqlite3
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path
from urllib.parse import quote
from typing import Any

from fastapi import Depends, FastAPI, HTTPException, Query, Request, Response
from fastapi.responses import FileResponse, JSONResponse, PlainTextResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from .. import __version__
from ..applications import TransitionError, create_application, transition
from ..autopilot import PrepareError, apply_pack, autopilot, coverage, discover_enabled, get_cfg, insights, prepare, prepare_matches
from ..export import resume_docx
from ..profile import import_resume
from ..documents import MAX_UPLOAD_BYTES, DocumentError, extract_text
from ..config import Config
from ..db import Database, connect
from ..discovery.adapters import URLS, detect_provider
from ..discovery.careers import CareerPageError, find_ats_sources
from ..discovery.ingest import run_source
from ..matching import DEFAULT_PREFS, clean_weights, get_prefs, rescore_all
from ..mail import MailError, MailService
from ..resume import render_text, save_resume, validate_resume
from ..runtime import detect, secure_cookies, worker_count
from ..security import CHALLENGE_MINUTES, Auth, Vault, role_allows
from ..util import now_iso
from .. import tenancy, ui_prefs
from starlette.concurrency import run_in_threadpool
from ..worker import WorkerPool, enqueue

COOKIE = "careeros_session"
# Requests an admin may still make while viewing another user's workspace (everything else is read-only then).
VIEW_AS_WRITABLE = {"/api/view-as", "/api/logout"}
MFA_COOKIE = "careeros_mfa"
STATIC = Path(__file__).resolve().parent.parent / "static"
# Python < 3.13 (e.g. the python:3.12 Docker image) may not map .woff2; register it explicitly.
mimetypes.add_type("font/woff2", ".woff2")
HIDDEN_TABLES = {"sessions", "credentials", "users", "recovery_codes", "mfa_challenges"}
EDITABLE_TABLES = {"jobs", "job_sources", "candidate_facts", "fact_evidence", "integrations", "schedules", "settings"}
SETTING_KEYS = {"discovery.min_interval_seconds", "ui.page_size"}


def make_handlers() -> dict:
    def per_user(db: Database, prepare_packs: bool = False) -> dict:
        current = tenancy.owner_or_none()
        user_ids = [current] if current is not None else tenancy.user_ids(db)
        results = {}
        for uid in user_ids:
            with tenancy.as_owner(uid):
                if not db.one("SELECT 1 FROM candidate_facts WHERE owner_id=current_owner() AND kind='skill' AND status='verified' LIMIT 1"):
                    continue
                result = {"rescored": rescore_all(db)}
                if prepare_packs:
                    result.update(prepare_matches(db))
                results[uid] = result
        return results

    def discover(db: Database, payload: dict) -> dict:
        result = run_source(db, int(payload["source_id"])) if payload.get("source_id") else discover_enabled(db)
        users = per_user(db, prepare_packs=True)
        return {"catalog": result, "rescored": sum(item["rescored"] for item in users.values()),
                "prepared": sum(len(item.get("prepared", [])) for item in users.values())}

    def rescore(db: Database, payload: dict) -> dict:
        users = per_user(db)
        return {"rescored": sum(result["rescored"] for result in users.values())}

    def scan_careers(db: Database, payload: dict) -> dict:
        from ..discovery import careers
        return careers.scan_into_sources(db, str(payload.get("url", "")), str(payload.get("company", "")))

    def scan_company(db: Database, payload: dict) -> dict:
        from .. import hunt
        return hunt.scan_company(db, str(payload.get("name", "")))

    from ..sync import live_sync
    return {"discover": discover, "rescore": rescore, "autopilot": autopilot, "scan_careers": scan_careers,
            "scan_company": scan_company, "live_sync": live_sync}


class Creds(BaseModel):
    username: str = Field(min_length=1, max_length=64)
    password: str = Field(min_length=1, max_length=256)


class UserIn(BaseModel):
    username: str
    password: str
    role: str = "operator"


class SourceIn(BaseModel):
    provider: str = ""
    tenant: str = ""
    company: str = ""
    url: str = ""


class FactIn(BaseModel):
    kind: str
    subject: str = Field(min_length=1, max_length=300)
    body: str = Field(default="", max_length=4000)
    level: str = "listed"
    start_date: str | None = None
    end_date: str | None = None
    evidence_source: str = ""
    evidence_quote: str = ""


def create_app(config: Config, start_worker: bool = True) -> FastAPI:
    config.ensure_dirs()
    db = Database(config.db_path)
    auth = Auth(db)
    vault = Vault(db, config.key_path)
    mail = MailService(
        vault,
        config.google_oauth_client_id,
        config.microsoft_oauth_client_id,
        config.mail_redirect_base or f"http://127.0.0.1:{config.port}",
    )
    saved_oauth = db.one("SELECT value FROM settings WHERE key='mail.oauth'")
    if saved_oauth:  # Explicitly saved values, including blank values, override environment variables.
        for provider, client_id in json.loads(saved_oauth["value"]).items():
            if provider in mail.client_ids:
                mail.client_ids[provider] = str(client_id or "")
    from ..discovery.adapters import set_credential_lookup
    set_credential_lookup(vault.get)
    from .. import ai as ai_module
    ai_module.set_vault(vault)
    handlers = make_handlers()
    worker = WorkerPool(db, handlers, size=worker_count())
    app = FastAPI(title="CareerOS", version=__version__, docs_url=None, redoc_url=None, openapi_url=None)
    app.state.db, app.state.worker, app.state.auth, app.state.mail = db, worker, auth, mail

    @app.on_event("startup")
    def _start() -> None:
        app.state.started_at = datetime.now(timezone.utc)
        if start_worker:
            # Scores are dropped by the isolation migration, and go stale when the scoring formula changes;
            # rebuild them per user in the background.
            from ..matching import FORMULA_VERSION
            if (db.one("SELECT 1 x FROM candidate_facts WHERE kind='skill' AND status='verified' LIMIT 1")
                    and (not db.one("SELECT 1 x FROM job_scores LIMIT 1")
                         or db.one("SELECT 1 x FROM job_scores WHERE formula_version<>? LIMIT 1", (FORMULA_VERSION,)))
                    and not db.one("SELECT 1 x FROM worker_jobs WHERE kind='rescore' AND status IN ('queued','running')")):
                with tenancy.as_owner(None):
                    enqueue(db, "rescore", {}, max_attempts=1)
            worker.start()

    @app.on_event("shutdown")
    def _stop() -> None:
        worker.stop()

    @app.middleware("http")
    async def security_headers(request: Request, call_next):
        if request.method not in ("GET", "HEAD", "OPTIONS"):
            origin = request.headers.get("origin")
            if origin and origin.split("://", 1)[-1] != request.headers.get("host"):
                return JSONResponse({"detail": "cross-origin request refused"}, status_code=403)
        # Bind the signed-in user's data scope before routing so every query in this request is filtered to it.
        session = await run_in_threadpool(auth.session, request.cookies.get(COOKIE)) if request.cookies.get(COOKIE) else None
        if (session and session["view_as"] and request.method not in ("GET", "HEAD", "OPTIONS")
                and request.url.path not in VIEW_AS_WRITABLE):
            return JSONResponse({"detail": f"read-only while viewing as {session['view_as']['username']}; exit the view to make changes"},
                                status_code=403)
        token = tenancy.set_owner(session["owner_id"] if session else None)
        try:
            resp = await call_next(request)
        finally:
            tenancy.reset_owner(token)
        resp.headers["X-Content-Type-Options"] = "nosniff"
        # Resume Studio previews its own PDFs in a same-origin iframe; every other response stays unframeable.
        framable = request.url.path.startswith("/api/studio/") and request.query_params.get("inline") == "1"
        resp.headers["X-Frame-Options"] = "SAMEORIGIN" if framable else "DENY"
        resp.headers["Referrer-Policy"] = "no-referrer"
        resp.headers["Content-Security-Policy"] = ("default-src 'self'; style-src 'self' 'unsafe-inline'; frame-ancestors "
                                                   + ("'self'" if framable else "'none'"))
        resp.headers["Cache-Control"] = "no-store"
        return resp

    def user_dep(needed: str):
        def dep(request: Request) -> dict:
            session = auth.session(request.cookies.get(COOKIE))
            if not session:
                raise HTTPException(401, "not signed in")
            if request.method not in ("GET", "HEAD") and request.headers.get("x-csrf-token") != session["csrf"]:
                raise HTTPException(403, "missing or invalid CSRF token")
            if not role_allows(session["role"], needed):
                raise HTTPException(403, f"requires {needed} role")
            if tenancy.owner_or_none() != session["owner_id"]:
                raise HTTPException(500, "data scope not bound for this request")
            return session
        return dep

    viewer, operator, admin = user_dep("viewer"), user_dep("operator"), user_dep("admin")

    def bad(exc: Exception) -> HTTPException:
        return HTTPException(400, str(exc))

    def mail_error(exc: MailError) -> HTTPException:
        return HTTPException(exc.status_code, str(exc))

    # ---------- auth ----------
    def mfa_challenge_response(response: Response, token: str) -> dict:
        """Password (or Supabase) step passed for a 2FA account: hand out only the pending-challenge cookie, never a session."""
        response.set_cookie(MFA_COOKIE, token, httponly=True, samesite="strict", max_age=CHALLENGE_MINUTES * 60,
                            path="/api/login/totp", secure=secure_cookies())
        return {"mfa_required": True}

    @app.get("/api/health")
    @app.get("/health")
    def health() -> dict:
        return {"ok": True, "version": __version__, "needs_setup": auth.needs_setup(),
                "worker_alive": worker.is_alive(), "worker_heartbeat": worker.heartbeat,
                "deployment": detect().public()}

    @app.post("/api/setup")
    def setup(body: Creds) -> dict:
        if not auth.needs_setup():
            raise HTTPException(409, "already set up")
        try:
            auth.create_user(body.username, body.password, "admin", actor="setup")
        except ValueError as exc:
            raise bad(exc)
        return {"ok": True}

    @app.post("/api/login")
    def login(body: Creds, response: Response) -> dict:
        result = auth.login(body.username, body.password)
        if not result:
            raise HTTPException(401, "invalid credentials or account locked")
        if "mfa_token" in result:
            return mfa_challenge_response(response, result["mfa_token"])
        response.set_cookie(COOKIE, result["token"], httponly=True,         samesite="strict", max_age=12 * 3600, path="/",
                                    secure=secure_cookies())
        return {"user": result["user"], "csrf": result["csrf"]}

    @app.post("/api/logout")
    def logout(request: Request, response: Response, s: dict = Depends(viewer)) -> dict:
        auth.logout(request.cookies.get(COOKIE))
        response.delete_cookie(COOKIE, path="/")
        return {"ok": True}

    @app.get("/api/me")
    def me(s: dict = Depends(viewer)) -> dict:
        return {"user": {"id": s["id"], "username": s["username"], "role": s["role"]}, "csrf": s["csrf"], "view_as": s["view_as"]}

    @app.get("/api/me/ui-prefs")
    def get_ui_prefs(s: dict = Depends(viewer)) -> dict:
        row = tenancy.get_setting_row(db, ui_prefs.KEY)
        if not row:
            return {"prefs": None, "updated_at": None}
        try:
            return {"prefs": json.loads(row["value"]), "updated_at": row["updated_at"]}
        except ValueError:
            return {"prefs": None, "updated_at": None}

    @app.put("/api/me/ui-prefs")
    def put_ui_prefs(body: dict, s: dict = Depends(viewer)) -> dict:
        """Personal interface preferences; any signed-in role may save its own (they change nothing but presentation)."""
        try:
            clean = ui_prefs.clean(body)
        except ValueError as e:
            raise HTTPException(400, str(e)) from None
        tenancy.put_setting(db, ui_prefs.KEY, clean, s["username"])
        return {"ok": True}

    @app.post("/api/view-as")
    def view_as(body: dict, request: Request, s: dict = Depends(admin)) -> dict:
        """Admin support view of one user's workspace: read-only, audited, cleared by sending user_id null."""
        target = body.get("user_id")
        if target in (None, "", s["id"]):
            auth.set_view_as(request.cookies.get(COOKIE), None)
            if s["view_as"]:
                db.audit(s["username"], "admin.view_as.stop", "user", s["view_as"]["id"])
            return {"view_as": None}
        if not isinstance(target, int):
            raise HTTPException(400, "user_id must be an integer or null")
        user = db.one("SELECT id, username FROM users WHERE id=? AND disabled=0", (target,))
        if not user:
            raise HTTPException(404, "user not found")
        auth.set_view_as(request.cookies.get(COOKIE), user["id"])
        db.audit(s["username"], "admin.view_as.start", "user", user["id"], json.dumps({"username": user["username"]}))
        return {"view_as": {"id": user["id"], "username": user["username"]}}

    # ---------- overview ----------
    @app.get("/api/overview")
    def overview(s: dict = Depends(viewer)) -> dict:
        count = lambda sql: db.one(sql)["n"]
        return {
            "jobs": {"open": count("SELECT COUNT(*) n FROM jobs WHERE status='open'"),
                     "stale": count("SELECT COUNT(*) n FROM jobs WHERE status='stale'"),
                     "closed": count("SELECT COUNT(*) n FROM jobs WHERE status='closed'")},
            "sources": count("SELECT COUNT(*) n FROM job_sources"),
            "sources_failing": count("SELECT COUNT(*) n FROM job_sources WHERE last_status='error'"),
            "facts": {"verified": count("SELECT COUNT(*) n FROM candidate_facts WHERE owner_id=current_owner() AND status='verified'"),
                      "proposed": count("SELECT COUNT(*) n FROM candidate_facts WHERE owner_id=current_owner() AND status='proposed'")},
            "applications": db.query("SELECT state, COUNT(*) n FROM applications WHERE owner_id=current_owner() GROUP BY state"),
            "awaiting_approval": count("SELECT COUNT(*) n FROM applications WHERE owner_id=current_owner() AND state='AWAITING_APPROVAL'"),
            "funnel": {
                "discovered": count("SELECT COUNT(*) n FROM jobs WHERE status='open'"),
                "matched": count("SELECT COUNT(*) n FROM job_scores sc JOIN jobs j ON j.id=sc.job_id WHERE sc.owner_id=current_owner() "
                                 "AND j.status='open' AND sc.verdict IN ('strong','possible')"),
                "ready": count("SELECT COUNT(*) n FROM applications WHERE owner_id=current_owner() AND state='AWAITING_APPROVAL'"),
                "approved": count("SELECT COUNT(*) n FROM applications WHERE owner_id=current_owner() AND state IN "
                                  "('APPROVED','SUBMITTING','SUBMITTED_UNVERIFIED','SUBMITTED_VERIFIED')"),
                "submitted": count("SELECT COUNT(*) n FROM applications WHERE owner_id=current_owner() AND state IN ('SUBMITTED_UNVERIFIED','SUBMITTED_VERIFIED')"),
                "interview": count("SELECT COUNT(*) n FROM applications WHERE owner_id=current_owner() AND UPPER(state) LIKE '%INTERVIEW%'"),
            },
            "queue": db.query("SELECT status, COUNT(*) n FROM worker_jobs GROUP BY status"),
            "worker": {"alive": worker.is_alive(), "paused": worker.paused, "heartbeat": worker.heartbeat,
                       "workers": worker.status()},
            "last_backup": (sorted((p.name for p in config.backup_dir.glob("*.db")), reverse=True) or [None])[0],
            "schema_version": connect(config.db_path).execute("PRAGMA user_version").fetchone()[0],
        }

    # ---------- jobs ----------
    @app.get("/api/jobs")
    def jobs(q: str = "", status: str = "", verdict: str = "", provider: str = "", limit: int = 50, offset: int = 0,
             since_hours: int = 0, sort: str = "score", remote: str = "", location: str = "", min_score: float = 0,
             hide_excluded: bool = False, s: dict = Depends(viewer)) -> dict:
        from .. import jobsearch
        where, args = ["1=1"], []
        text_where, text_args = jobsearch.filters(q[:200], location=location[:100],
                                                  remote={"1": True, "true": True, "0": False, "false": False}.get(remote.lower()))
        where += text_where
        args += text_args
        if min_score > 0:
            where.append("sc.score>=?")
            args.append(min(float(min_score), 100.0))
        if hide_excluded:
            where.append("COALESCE(sc.verdict,'')<>'excluded'")
        for col, val in (("j.status", status), ("sc.verdict", verdict), ("j.provider", provider)):
            if val:
                where.append(f"{col}=?")
                args.append(val)
        if since_hours > 0:
            where.append("j.first_seen_at>=?")
            args.append((datetime.now(timezone.utc) - timedelta(hours=min(since_hours, 24 * 90))).strftime("%Y-%m-%dT%H:%M:%S"))
        order = {"newest": "j.first_seen_at DESC, j.id DESC", "company": "j.company COLLATE NOCASE, COALESCE(sc.score,-1) DESC",
                 "score": "COALESCE(sc.score,-1) DESC, j.id DESC"}.get(sort, "COALESCE(sc.score,-1) DESC, j.id DESC")
        base = f"FROM jobs j LEFT JOIN job_scores sc ON sc.job_id=j.id AND sc.owner_id=current_owner() LEFT JOIN applications a ON a.job_id=j.id AND a.owner_id=current_owner() WHERE {' AND '.join(where)}"
        rows = db.query(
            "SELECT j.id, j.title, j.company, j.location, j.remote, j.provider, j.status, j.url, j.posted_at, j.injection_flags,"
            f" j.first_seen_at, j.salary_min, j.salary_max, j.salary_currency, sc.score, sc.verdict,"
            f" json_extract(sc.breakdown, '$.summary') AS match_summary, a.state AS app_state, a.id AS app_id {base} ORDER BY {order} LIMIT ? OFFSET ?",
            (*args, max(1, min(limit, 200)), max(offset, 0)))
        for row in rows:
            try:
                row["match_summary"] = json.loads(row["match_summary"]) if row.get("match_summary") else None
            except (TypeError, ValueError):
                row["match_summary"] = None
        return {"total": db.one(f"SELECT COUNT(*) n {base}", tuple(args))["n"], "rows": rows,
                "limit": max(1, min(limit, 200)), "offset": max(offset, 0)}

    @app.get("/api/jobs/providers")
    def job_providers(s: dict = Depends(viewer)) -> list:
        return db.query("SELECT provider, COUNT(*) n FROM jobs WHERE status='open' GROUP BY provider ORDER BY n DESC")

    @app.get("/api/jobs/{job_id}")
    def job_detail(job_id: int, s: dict = Depends(viewer)) -> dict:
        job = db.one("SELECT * FROM jobs WHERE id=?", (job_id,))
        if not job:
            raise HTTPException(404, "not found")
        score = db.one("SELECT * FROM job_scores WHERE owner_id=current_owner() AND job_id=?", (job_id,))
        if score:
            score["breakdown"] = json.loads(score["breakdown"])
        analysis = db.one("SELECT analysis, dropped, model, created_at, content_hash FROM job_analysis WHERE job_id=?", (job_id,))
        if analysis:
            analysis = {"analysis": json.loads(analysis["analysis"]), "dropped": json.loads(analysis["dropped"]),
                        "model": analysis["model"], "created_at": analysis["created_at"],
                        "current": analysis["content_hash"] == job["content_hash"]}
        return {"job": job, "score": score, "analysis": analysis,
                "application": db.one("SELECT * FROM applications WHERE owner_id=current_owner() AND job_id=?", (job_id,))}

    @app.post("/api/jobs/rescore")
    def jobs_rescore(s: dict = Depends(operator)) -> dict:
        return {"rescored": rescore_all(db)}

    @app.post("/api/jobs/{job_id}/cover-letter")
    def cover_letter_create(job_id: int, s: dict = Depends(operator)) -> dict:
        from ..cover import save_cover_letter
        try:
            return save_cover_letter(db, job_id, s["username"])
        except ValueError as exc:
            raise HTTPException(404, str(exc))

    @app.get("/api/cover-letters/{cid}/docx")
    def cover_letter_download(cid: int, s: dict = Depends(viewer)) -> Response:
        from ..cover import cover_letter_docx, validate_cover_letter
        row = db.one("SELECT content FROM cover_letters WHERE owner_id=current_owner() AND id=?", (cid,))
        if not row:
            raise HTTPException(404, "not found")
        content = json.loads(row["content"])
        check = validate_cover_letter(db, content)
        if not check["valid"]:
            raise HTTPException(409, {"message": "cover letter no longer passes evidence validation", "problems": check["problems"]})
        return Response(cover_letter_docx(content), media_type="application/vnd.openxmlformats-officedocument.wordprocessingml.document",
                        headers={"Content-Disposition": 'attachment; filename="cover-letter.docx"'})

    @app.post("/api/jobs/import")
    def jobs_import(body: dict, s: dict = Depends(operator)) -> dict:
        from ..jobimport import JobImportError, import_job_text, import_job_url
        try:
            if str(body.get("description") or "").strip():
                out = import_job_text(db, str(body.get("title") or ""), str(body.get("company") or ""),
                                      str(body["description"]), str(body.get("url") or ""), str(body.get("location") or ""))
            else:
                out = import_job_url(db, str(body.get("url") or ""))
        except JobImportError as exc:
            raise bad(exc)
        db.audit(s["username"], "job.import", "job", out["job_id"], json.dumps({"method": out["method"]}))
        return out

    # ---------- sources ----------
    def resolve_source(body: SourceIn) -> tuple[str, str]:
        if body.url:
            found = detect_provider(body.url)
            if not found:
                raise HTTPException(400, "could not recognise a supported ATS board in that URL")
            return found
        if body.provider not in URLS:
            raise HTTPException(400, f"provider must be one of {sorted(URLS)}")
        return body.provider, body.tenant

    @app.get("/api/sources")
    def sources(s: dict = Depends(viewer)) -> list:
        return db.query("SELECT s.*, (SELECT COUNT(*) FROM jobs j WHERE j.source_id=s.id AND j.status='open') AS open_jobs "
                        "FROM job_sources s WHERE s.provider != 'manual' ORDER BY s.id DESC LIMIT 500")

    @app.get("/api/providers")
    def providers(s: dict = Depends(viewer)) -> list:
        return sorted(URLS)

    @app.post("/api/sources")
    def add_source(body: SourceIn, s: dict = Depends(operator)) -> dict:
        provider, tenant = resolve_source(body)
        from ..discovery.adapters import valid_tenant
        if not valid_tenant(provider, tenant):
            raise HTTPException(400, "invalid tenant")
        with db.tx() as conn:
            conn.execute("INSERT OR IGNORE INTO job_sources (provider, tenant, company, created_at) VALUES (?,?,?,?)",
                         (provider, tenant, body.company, now_iso()))
            row = conn.execute("SELECT id FROM job_sources WHERE provider=? AND tenant=?", (provider, tenant)).fetchone()
            db.audit(s["username"], "source.add", "source", row["id"], conn=conn)
        enqueue(db, "discover", {"source_id": row["id"]}, idem_key=f"discover-new:{row['id']}")
        return {"id": row["id"], "provider": provider, "tenant": tenant}

    @app.post("/api/sources/bulk")
    def bulk_sources(body: dict, s: dict = Depends(operator)) -> dict:
        added, queued, rejected = 0, 0, []
        for line in str(body.get("text", "")).splitlines()[:500]:
            line = line.strip()
            if not line:
                continue
            prefix, sep, rest = line.partition(":")
            if sep and prefix.strip().lower() in URLS and not rest.startswith("//"):
                found = (prefix.strip().lower(), rest.strip())
            else:
                found = detect_provider(line) if "." in line else None
            if not found and line.lower().startswith(("http://", "https://")):
                key = "scan:" + line[:1000]
                owner_id = tenancy.owner_or_none()
                stored_key = f"u{owner_id}:{key}" if owner_id is not None else key
                if not db.one("SELECT 1 x FROM worker_jobs WHERE idem_key=?", (stored_key,)):
                    enqueue(db, "scan_careers", {"url": line[:2000]}, idem_key=key, max_attempts=1)
                    queued += 1
                continue
            if not found or found[0] not in URLS:
                rejected.append(line[:100])
                continue
            try:
                add_source(SourceIn(provider=found[0], tenant=found[1]), s)
                added += 1
            except HTTPException:
                rejected.append(line[:100])
        return {"added": added, "queued": queued, "rejected": rejected}

    @app.post("/api/admin/sources/import-catalog")
    def import_source_catalog(body: dict, s: dict = Depends(admin)) -> dict:
        from ..discovery.catalog import CatalogError, import_catalog
        try:
            limit = int(body.get("limit", 500))
        except (TypeError, ValueError):
            raise HTTPException(400, "limit must be a number")
        providers = body.get("providers")
        try:
            return import_catalog(db, limit, providers if isinstance(providers, list) else None, s["username"])
        except CatalogError as exc:
            raise HTTPException(502, str(exc))

    @app.get("/api/admin/storage")
    def storage_status(_s: dict = Depends(admin)) -> dict:
        from ..discovery.catalog import ATTRIBUTION, db_bytes, db_cap_bytes, db_full
        used, cap = db_bytes(db), db_cap_bytes(db.path)
        return {"used_bytes": used, "cap_bytes": cap, "full": db_full(db), "attribution": ATTRIBUTION,
                "open_jobs": db.one("SELECT COUNT(*) n FROM jobs WHERE status='open'")["n"],
                "sources": db.one("SELECT COUNT(*) n FROM job_sources")["n"]}

    @app.post("/api/sources/discover")
    def discover_sources(body: dict, s: dict = Depends(operator)) -> dict:
        url = str(body.get("url", "")).strip()[:2000]
        if not url:
            raise HTTPException(400, "enter a careers page URL")
        try:
            found = find_ats_sources(url)
        except CareerPageError as exc:
            raise HTTPException(400, str(exc))
        company = str(body.get("company", "")).strip()[:200]
        added = []
        for item in found:
            row = add_source(SourceIn(provider=item["provider"], tenant=item["tenant"], company=company), s)
            enqueue(db, "discover", {"source_id": row["id"]}, idem_key=f"discover-new:{row['id']}")
            added.append({"provider": item["provider"], "tenant": item["tenant"], "confirmed": item.get("confirmed", True)})
        db.audit(s["username"], "source.discover", "source", "", json.dumps({"url": url, "found": added}))
        return {"added": added, "found": found}

    @app.post("/api/hunt")
    def hunt_start(body: dict, s: dict = Depends(operator)) -> dict:
        from ..hunt import start_hunt
        try:
            return start_hunt(db, body, s["username"])
        except ValueError as exc:
            raise bad(exc)

    @app.get("/api/hunt")
    def hunt_status(s: dict = Depends(viewer)) -> dict:
        scans = db.query("SELECT payload, status, result, last_error FROM worker_jobs WHERE kind='scan_company' ORDER BY id DESC LIMIT 100")
        companies = []
        for row in scans:
            result = json.loads(row["result"]) if row["result"] else {}
            companies.append({"name": json.loads(row["payload"]).get("name", ""), "status": row["status"],
                              "found": [f"{f['provider']}:{f['tenant']}" + ("" if f.get("confirmed", True) else " (unconfirmed)")
                                        for f in result.get("found", [])],
                              "error": row["last_error"]})
        count = lambda sql: db.one(sql)["n"]
        return {"companies": companies,
                "pending_work": count("SELECT COUNT(*) n FROM worker_jobs WHERE status IN ('queued','running')"),
                "sources": count("SELECT COUNT(*) n FROM job_sources"),
                "open_jobs": count("SELECT COUNT(*) n FROM jobs WHERE status='open'"),
                "good_matches": count("SELECT COUNT(*) n FROM job_scores s JOIN jobs j ON j.id=s.job_id AND s.owner_id=current_owner() "
                                      "WHERE j.status='open' AND s.verdict IN ('strong','possible')"),
                "awaiting_approval": count("SELECT COUNT(*) n FROM applications WHERE owner_id=current_owner() AND state='AWAITING_APPROVAL'"),
                "verified_facts": count("SELECT COUNT(*) n FROM candidate_facts WHERE owner_id=current_owner() AND status='verified'"),
                "prefs": get_prefs(db)}

    @app.patch("/api/sources/{sid}")
    def patch_source(sid: int, body: dict, s: dict = Depends(operator)) -> dict:
        db.execute("UPDATE job_sources SET enabled=? WHERE id=?", (int(bool(body.get("enabled"))), sid))
        db.audit(s["username"], "source.update", "source", sid, json.dumps({"enabled": bool(body.get("enabled"))}))
        return {"ok": True}

    @app.delete("/api/sources/{sid}")
    def delete_source(sid: int, s: dict = Depends(admin)) -> dict:
        db.execute("DELETE FROM job_sources WHERE id=?", (sid,))
        db.audit(s["username"], "source.delete", "source", sid)
        return {"ok": True}

    @app.post("/api/sources/{sid}/run")
    def run_source_now(sid: int, s: dict = Depends(operator)) -> dict:
        db.execute("UPDATE job_sources SET next_run_at=NULL WHERE id=?", (sid,))
        job_id = enqueue(db, "discover", {"source_id": sid})
        db.audit(s["username"], "source.run", "source", sid)
        return {"queued": job_id}

    @app.post("/api/discover")
    def discover_all(s: dict = Depends(operator)) -> dict:
        return {"queued": enqueue(db, "discover", {})}

    # ---------- candidate facts ----------
    @app.get("/api/facts")
    def facts(status: str = "", s: dict = Depends(viewer)) -> list:
        rows = db.query("SELECT f.*, (SELECT COUNT(*) FROM fact_evidence e WHERE e.fact_id=f.id) AS evidence_count "
                        "FROM candidate_facts f WHERE f.owner_id=current_owner()" + (" AND f.status=?" if status else "") + " ORDER BY f.kind, f.subject",
                        (status,) if status else ())
        return rows

    @app.post("/api/facts")
    def add_fact(body: FactIn, s: dict = Depends(operator)) -> dict:
        try:
            with db.tx() as conn:
                fid = conn.execute("INSERT INTO candidate_facts (kind, subject, body, level, start_date, end_date, created_at) "
                                   "VALUES (?,?,?,?,?,?,?)", (body.kind, body.subject, body.body, body.level, body.start_date,
                                                              body.end_date, now_iso())).lastrowid
                if body.evidence_source:
                    conn.execute("INSERT INTO fact_evidence (fact_id, source, quote, created_at) VALUES (?,?,?,?)",
                                 (fid, body.evidence_source, body.evidence_quote, now_iso()))
                db.audit(s["username"], "fact.add", "fact", fid, conn=conn)
        except sqlite3.IntegrityError as exc:
            raise bad(exc)
        return {"id": fid}

    @app.post("/api/facts/{fid}/status")
    def fact_status(fid: int, body: dict, s: dict = Depends(operator)) -> dict:
        status = body.get("status")
        if status not in ("proposed", "verified", "rejected"):
            raise HTTPException(400, "invalid status")
        if not db.one("SELECT 1 FROM candidate_facts WHERE owner_id=current_owner() AND id=?", (fid,)):
            raise HTTPException(404, "not found")
        if status == "verified" and not db.one("SELECT 1 x FROM fact_evidence WHERE fact_id=?", (fid,)):
            raise HTTPException(400, "attach evidence before verifying a fact")
        db.execute("UPDATE candidate_facts SET status=?, verified_by=?, verified_at=? WHERE owner_id=current_owner() AND id=?",
                   (status, s["username"] if status == "verified" else None, now_iso() if status == "verified" else None, fid))
        db.audit(s["username"], "fact.status", "fact", fid, json.dumps({"status": status}))
        rescore_all(db)
        return {"ok": True}

    @app.post("/api/facts/{fid}/evidence")
    def add_evidence(fid: int, body: dict, s: dict = Depends(operator)) -> dict:
        if not str(body.get("source", "")).strip():
            raise HTTPException(400, "source is required")
        if not db.one("SELECT 1 FROM candidate_facts WHERE owner_id=current_owner() AND id=?", (fid,)):
            raise HTTPException(404, "not found")
        db.execute("INSERT INTO fact_evidence (fact_id, source, quote, created_at) VALUES (?,?,?,?)",
                   (fid, str(body["source"])[:500], str(body.get("quote", ""))[:2000], now_iso()))
        return {"ok": True}

    @app.get("/api/facts/{fid}/evidence")
    def get_evidence(fid: int, s: dict = Depends(viewer)) -> list:
        if not db.one("SELECT 1 FROM candidate_facts WHERE owner_id=current_owner() AND id=?", (fid,)):
            raise HTTPException(404, "not found")
        return db.query("SELECT * FROM fact_evidence WHERE fact_id=?", (fid,))

    @app.delete("/api/facts/{fid}")
    def delete_fact(fid: int, s: dict = Depends(operator)) -> dict:
        if not db.execute("DELETE FROM candidate_facts WHERE owner_id=current_owner() AND id=?", (fid,)):
            raise HTTPException(404, "not found")
        db.audit(s["username"], "fact.delete", "fact", fid)
        return {"ok": True}

    @app.get("/api/prefs")
    def prefs(s: dict = Depends(viewer)) -> dict:
        return get_prefs(db)

    @app.put("/api/prefs")
    def put_prefs(body: dict, s: dict = Depends(operator)) -> dict:
        unknown = set(body) - set(DEFAULT_PREFS)
        if unknown:
            raise HTTPException(400, f"unknown keys: {sorted(unknown)}")
        if "weights" in body:
            try:
                body = {**body, "weights": clean_weights(body["weights"])}
            except ValueError as e:
                raise HTTPException(400, str(e)) from None
        merged = {**DEFAULT_PREFS, **body}
        tenancy.put_setting(db, "matching.prefs", merged, s["username"])
        db.audit(s["username"], "prefs.update", "settings", "matching.prefs")
        return {"rescored": rescore_all(db)}

    # ---------- resumes & applications ----------
    @app.post("/api/resumes/validate")
    def resume_validate(body: dict, s: dict = Depends(viewer)) -> dict:
        return validate_resume(db, body.get("content") or {})

    @app.post("/api/resumes")
    def resume_save(body: dict, s: dict = Depends(operator)) -> dict:
        return save_resume(db, str(body.get("title", "Untitled"))[:200], body.get("content") or {}, body.get("job_id"), s["username"])

    @app.get("/api/resumes")
    def resumes(s: dict = Depends(viewer)) -> list:
        return db.query("SELECT id, job_id, title, valid, content_hash, created_at FROM resume_versions WHERE owner_id=current_owner() ORDER BY id DESC")

    @app.get("/api/resumes/{rid}")
    def resume_get(rid: int, s: dict = Depends(viewer)) -> dict:
        row = db.one("SELECT * FROM resume_versions WHERE owner_id=current_owner() AND id=?", (rid,))
        if not row:
            raise HTTPException(404, "not found")
        content = json.loads(row["content"])
        return {**row, "content": content, "validation": json.loads(row["validation"]), "text": render_text(db, content)}

    @app.get("/api/applications")
    def applications(state: str = "", s: dict = Depends(viewer)) -> list:
        return db.query("SELECT a.*, j.title, j.company, j.url, j.apply_url, sc.score, sc.verdict FROM applications a "
                        "JOIN jobs j ON j.id=a.job_id AND a.owner_id=current_owner() "
                        "LEFT JOIN job_scores sc ON sc.job_id=a.job_id AND sc.owner_id=current_owner() "
                        "WHERE 1=1" + (" AND a.state=?" if state else "") + " ORDER BY a.updated_at DESC", (state,) if state else ())

    @app.post("/api/applications")
    def app_create(body: dict, s: dict = Depends(operator)) -> dict:
        try:
            return create_application(db, int(body["job_id"]), s["username"])
        except (TransitionError, KeyError, ValueError) as exc:
            raise bad(exc)

    @app.get("/api/applications/{aid}")
    def app_get(aid: int, s: dict = Depends(viewer)) -> dict:
        row = db.one("SELECT * FROM applications WHERE owner_id=current_owner() AND id=?", (aid,))
        if not row:
            raise HTTPException(404, "not found")
        return {**row, "events": db.query("SELECT * FROM application_events WHERE application_id=? ORDER BY id", (aid,))}

    @app.post("/api/applications/{aid}/transition")
    def app_transition(aid: int, body: dict, s: dict = Depends(operator)) -> dict:
        try:
            return transition(db, aid, str(body.get("to", "")), s["username"], str(body.get("note", ""))[:1000],
                              body.get("resume_id"), body.get("evidence"))
        except TransitionError as exc:
            if str(exc) in ("application not found", "resume not found"):
                raise HTTPException(404, "not found")
            raise bad(exc)

    # ---------- queue & schedules ----------
    @app.get("/api/queue")
    def queue(status: str = "", s: dict = Depends(viewer)) -> list:
        return db.query("SELECT id, kind, payload, status, attempts, max_attempts, run_after, last_error, result, created_at, finished_at "
                        "FROM worker_jobs" + (" WHERE status=?" if status else "") + " ORDER BY id DESC LIMIT 200", (status,) if status else ())

    @app.post("/api/queue/{qid}/{action}")
    def queue_action(qid: int, action: str, s: dict = Depends(operator)) -> dict:
        if action == "retry":
            n = db.execute("UPDATE worker_jobs SET status='queued', attempts=0, run_after=?, last_error=NULL WHERE id=? AND status IN ('failed','dead','cancelled')",
                           (now_iso(), qid))
        elif action == "cancel":
            n = db.execute("UPDATE worker_jobs SET status='cancelled', finished_at=? WHERE id=? AND status='queued'", (now_iso(), qid))
        else:
            raise HTTPException(400, "unknown action")
        db.audit(s["username"], f"queue.{action}", "worker_job", qid)
        return {"ok": True}

    @app.post("/api/worker/{action}")
    def worker_action(action: str, body: dict | None = None, s: dict = Depends(operator)) -> dict:
        if action not in ("pause", "resume"):
            raise HTTPException(400, "unknown action")
        if action == "pause":
            worker.pause(str((body or {}).get("reason") or "user")[:40], s["username"])
        else:
            worker.resume()
        db.audit(s["username"], f"worker.{action}")
        return {"paused": worker.paused, "pause": worker.pause_info}

    @app.get("/api/sync")
    def sync_state(s: dict = Depends(viewer)) -> dict:
        from .. import sync
        row = db.one("SELECT value, updated_at FROM settings WHERE key=?", (sync.STATUS,))
        running = db.one("SELECT 1 FROM worker_jobs WHERE kind='live_sync' AND status='running'") is not None
        return {**sync.get_config(db), "last": json.loads(row["value"]) if row else None,
                "updated_at": row["updated_at"] if row else None, "running": running,
                "worker": {"alive": worker.is_alive(), "paused": worker.paused, "pause": worker.pause_info},
                "sources": db.one("SELECT COUNT(*) total, COALESCE(SUM(enabled),0) enabled, "
                                  "COALESCE(SUM(last_status='error'),0) failing FROM job_sources"),
                "min_interval": sync.MIN_INTERVAL, "server_time": now_iso()}

    @app.post("/api/sync")
    def sync_update(body: dict, s: dict = Depends(admin)) -> dict:
        from .. import sync
        cur = sync.get_config(db)
        cfg = sync.set_config(db, body.get("enabled", cur["enabled"]), int(body.get("interval_seconds", cur["interval_seconds"])), s["username"])
        if body.get("run_now"):
            from ..worker import enqueue
            enqueue(db, "live_sync", {"force": True}, max_attempts=1)
        db.audit(s["username"], "sync.update")
        return cfg

    @app.get("/api/schedules")
    def schedules(s: dict = Depends(viewer)) -> list:
        return db.query("SELECT * FROM schedules ORDER BY id")

    @app.post("/api/schedules")
    def add_schedule(body: dict, s: dict = Depends(admin)) -> dict:
        if body.get("kind") not in handlers:
            raise HTTPException(400, f"kind must be one of {sorted(handlers)}")
        minutes = int(body.get("interval_minutes", 0))
        if minutes < 5:
            raise HTTPException(400, "interval must be at least 5 minutes")
        try:
            sid = db.execute("INSERT INTO schedules (name, kind, payload, interval_minutes) VALUES (?,?,?,?)",
                             (str(body.get("name") or body["kind"])[:100], body["kind"], json.dumps(body.get("payload") or {}), minutes))
        except sqlite3.IntegrityError as exc:
            raise bad(exc)
        db.audit(s["username"], "schedule.add", "schedule", sid)
        return {"id": sid}

    @app.patch("/api/schedules/{sid}")
    def patch_schedule(sid: int, body: dict, s: dict = Depends(admin)) -> dict:
        db.execute("UPDATE schedules SET enabled=? WHERE id=?", (int(bool(body.get("enabled"))), sid))
        db.audit(s["username"], "schedule.update", "schedule", sid)
        return {"ok": True}

    @app.delete("/api/schedules/{sid}")
    def delete_schedule(sid: int, s: dict = Depends(admin)) -> dict:
        db.execute("DELETE FROM schedules WHERE id=?", (sid,))
        db.audit(s["username"], "schedule.delete", "schedule", sid)
        return {"ok": True}

    # ---------- integrations & credentials ----------
    @app.get("/api/integrations")
    def integrations(s: dict = Depends(viewer)) -> list:
        return db.query("SELECT * FROM integrations ORDER BY category, name")

    @app.post("/api/integrations/import")
    def import_integrations(s: dict = Depends(admin)) -> dict:
        path = Path.cwd() / "docs" / "integrations" / "resource_catalogue.csv"
        if not path.exists():
            raise HTTPException(404, "resource_catalogue.csv not found")
        added = 0
        with path.open(newline="", encoding="utf-8-sig") as fh, db.tx() as conn:
            for row in csv.DictReader(fh):
                name = (row.get("name") or row.get("Name") or "").strip()
                if name:
                    added += conn.execute("INSERT OR IGNORE INTO integrations (name, category, notes) VALUES (?,?,?)",
                                          (name, (row.get("category") or row.get("Category") or "")[:100],
                                           (row.get("notes") or row.get("Notes") or "")[:1000])).rowcount
        return {"added": added}

    @app.patch("/api/integrations/{iid}")
    def patch_integration(iid: int, body: dict, s: dict = Depends(admin)) -> dict:
        status = body.get("status")
        if status not in ("catalogued", "planned", "configured", "disabled"):
            raise HTTPException(400, "invalid status")
        db.execute("UPDATE integrations SET status=?, notes=COALESCE(?, notes) WHERE id=?", (status, body.get("notes"), iid))
        db.audit(s["username"], "integration.update", "integration", iid)
        return {"ok": True}

    @app.get("/api/mail/status")
    def mail_status(s: dict = Depends(viewer)) -> list[dict[str, object]]:
        return mail.status(s["id"])

    @app.get("/api/mail/setup-info")
    def mail_setup_info(request: Request, s: dict = Depends(viewer)) -> dict:
        from ..runtime import redirect_diagnostics
        host = request.headers.get("x-forwarded-host") or request.headers.get("host", "")
        return {"redirect": {p: f"{mail.redirect_base}/api/mail/oauth/{p}/callback" for p in ("gmail", "microsoft")},
                "has_secret": {p: vault.get(f"mail:client_secret:{p}") is not None for p in ("gmail", "microsoft")},
                "current_host": request.headers.get("host", ""),
                "diagnostics": redirect_diagnostics(mail.redirect_base, config.port, host)}

    @app.post("/api/mail/{provider}/imap/connect")
    def mail_imap_connect(provider: str, body: dict, s: dict = Depends(operator)) -> dict:
        """Sign in with an app password; the password is validated against the server then stored in the Vault only."""
        try:
            out = mail.connect_imap(provider, s["id"], s["username"], body.get("email"), body.get("password"),
                                    body.get("host") or None, body.get("port") or None,
                                    body.get("smtp_host") or None, body.get("smtp_port") or None)
        except MailError as exc:
            raise mail_error(exc)
        db.audit(s["username"], "mail.imap.connect", "mail", provider, json.dumps({"method": "imap"}))
        return out

    @app.post("/api/mail/{provider}/connect")
    def mail_connect(provider: str, access: str = Query(default="full"), s: dict = Depends(operator)) -> dict[str, str]:
        try:
            return {"authorization_url": mail.begin_authorization(provider, s["id"], s["username"], access=access)}
        except MailError as exc:
            raise mail_error(exc)

    @app.get("/api/mail/oauth/{provider}/callback")
    def mail_oauth_callback(provider: str, request: Request) -> Response:
        state = request.query_params.get("state", "")
        provider_error = request.query_params.get("error_description") or request.query_params.get("error")
        if provider_error:
            try:
                mail.cancel_authorization(provider, state)
            except MailError:
                pass
            message = "Authorization was cancelled" if provider_error in ("access_denied", "user_cancelled") else provider_error
            return RedirectResponse(f"/#mail?error={quote(message[:300], safe='')}", status_code=303)
        try:
            mail.complete_authorization(provider, state, request.query_params.get("code", ""))
        except MailError as exc:
            return RedirectResponse(f"/#mail?error={quote(str(exc)[:300], safe='')}", status_code=303)
        return RedirectResponse("/#mail", status_code=303)

    @app.get("/api/mail/{provider}/inbox")
    def mail_inbox(
        provider: str,
        limit: int = Query(default=20, ge=1, le=25),
        s: dict = Depends(viewer),
    ) -> list[dict[str, object]]:
        try:
            return mail.inbox(provider, s["id"], limit)
        except MailError as exc:
            raise mail_error(exc)

    @app.delete("/api/mail/{provider}/connection")
    def mail_disconnect(provider: str, s: dict = Depends(operator)) -> dict[str, bool]:
        try:
            mail.disconnect(provider, s["id"], s["username"])
        except MailError as exc:
            raise mail_error(exc)
        return {"ok": True}

    from .connectors import register_connectors
    github_svc, linkedin_svc = register_connectors(app, db, vault, mail, viewer, operator, admin,
                                                   config.mail_redirect_base or f"http://127.0.0.1:{config.port}")

    # Feature modules in api/ext_*.py each expose register(app, ctx); they own their own routes.
    import importlib
    ext_ctx = {"db": db, "vault": vault, "mail": mail, "viewer": viewer, "operator": operator, "admin": admin,
               "github": github_svc, "linkedin": linkedin_svc, "config": config, "worker": worker, "auth": auth,
               "mfa_challenge_response": mfa_challenge_response, "session_cookie": COOKIE, "mfa_cookie": MFA_COOKIE}
    for ext in ("ext_outreach", "ext_enrich", "ext_copilot", "ext_cloud", "ext_mfa", "ext_studio"):
        try:
            module = importlib.import_module(f".{ext}", __package__)
        except ModuleNotFoundError as exc:
            if exc.name and exc.name.endswith(ext):
                continue
            raise
        module.register(app, ext_ctx)

    # ---------- admin: AI models and external APIs ----------
    API_CONNECTIONS = {
        "adzuna": {"label": "Adzuna job search", "docs": "https://developer.adzuna.com/signup",
                   "about": "Job listings for India and 18 other countries. Free evaluation key; check the terms because behind-login use can require a commercial licence.",
                   "fields": [{"name": "app_id", "label": "Application ID"}, {"name": "app_key", "label": "Application key"}]},
        "startupjobs": {"label": "Startup Jobs", "docs": "https://startup.jobs/account/api_keys",
                        "about": "Remote startup listings. Free API key required; link each job to Startup Jobs and credit the source.",
                        "fields": [{"name": "api_key", "label": "API key"}]},
        "himalayas": {"label": "Himalayas", "docs": "https://himalayas.app/api-keys",
                      "about": "Optional free key raises remote-job API limits. Without one, keyless search still works.",
                      "fields": [{"name": "api_key", "label": "Optional API key"}]},
    }

    def api_status(name: str) -> dict:
        spec = API_CONNECTIONS[name]
        configured = all(vault.get(f"api:{name}_{f['name']}") for f in spec["fields"])
        return {"name": name, **{k: spec[k] for k in ("label", "docs", "about")},
                "fields": [{"name": f["name"], "label": f["label"]} for f in spec["fields"]], "configured": configured}

    @app.get("/api/admin/ai")
    def admin_ai(s: dict = Depends(admin)) -> dict:
        from ..llm import public_config, usage_summary
        return {"llm": public_config(db, vault), "usage": usage_summary(db),
                "apis": [api_status(n) for n in API_CONNECTIONS],
                "mail": {p: {"configured": bool(cid), "client_id": cid,
                             "has_secret": vault.get(f"mail:client_secret:{p}") is not None}
                         for p, cid in mail.client_ids.items()},
                "mail_redirect": {p: f"{mail.redirect_base}/api/mail/oauth/{p}/callback" for p in mail.client_ids}}

    @app.put("/api/admin/llm")
    def admin_llm_save(body: dict, s: dict = Depends(admin)) -> dict:
        from ..llm import LLMError, save_config
        try:
            return save_config(db, vault, body, s["username"])
        except LLMError as exc:
            raise bad(exc)

    @app.delete("/api/admin/llm/providers/{entry_id}")
    def admin_llm_remove(entry_id: str, s: dict = Depends(admin)) -> dict:
        from ..llm import remove_provider
        return remove_provider(db, vault, entry_id, s["username"])

    @app.put("/api/admin/llm/order")
    def admin_llm_order(body: dict, s: dict = Depends(admin)) -> dict:
        from ..llm import LLMError, reorder
        try:
            return reorder(db, vault, [str(i) for i in body.get("ids") or []], s["username"])
        except LLMError as exc:
            raise bad(exc)

    @app.delete("/api/admin/llm/key")
    def admin_llm_forget(s: dict = Depends(admin)) -> dict:
        from ..llm import KEY_NAME
        vault.delete(KEY_NAME, s["username"])
        return {"ok": True}

    @app.post("/api/admin/llm/test")
    def admin_llm_test(id: str = Query(default=""), s: dict = Depends(admin)) -> dict:
        from ..llm import LLMError, complete
        try:
            out = complete(db, vault, "You are a connectivity check. Reply with the single word OK.", "Connection test.",
                           require_enabled=False, purpose="connection_test", only_id=id or None)
        except LLMError as exc:
            raise bad(exc)
        db.audit(s["username"], "llm.test", "llm", out["provider_id"], json.dumps({"model": out["model"], "latency_ms": out["latency_ms"]}))
        return {"ok": True, "reply": out["text"][:200], "model": out["model"], "provider_id": out["provider_id"],
                "latency_ms": out["latency_ms"]}

    @app.get("/api/admin/llm/models")
    def admin_llm_models(id: str = Query(default="primary"), s: dict = Depends(admin)) -> dict:
        from ..llm import LLMError, list_models
        try:
            return list_models(db, vault, id)
        except LLMError as exc:
            raise bad(exc)

    @app.post("/api/admin/llm/probe")
    def admin_llm_probe(body: dict, s: dict = Depends(admin)) -> dict:
        from ..llm import LLMError, probe_models
        try:
            results = probe_models(db, vault, str(body.get("id") or "primary"), list(body.get("models") or []))
        except LLMError as exc:
            raise bad(exc)
        db.audit(s["username"], "llm.probe", "llm", str(body.get("id") or "primary"),
                 json.dumps({r["model"]: r["ok"] for r in results}))
        return {"results": results}

    @app.post("/api/admin/llm/resume")
    def admin_llm_resume(s: dict = Depends(admin)) -> dict:
        from ..llm import clear_cooldowns, public_config
        clear_cooldowns(db, s["username"])
        return public_config(db, vault)

    @app.get("/api/ai/status")
    def ai_status(s: dict = Depends(viewer)) -> dict:
        """Non-secret AI health for every signed-in user: which providers are active or paused, and recent success."""
        from ..llm import _cooldowns, get_chain
        cool, since = _cooldowns(db), (datetime.now(timezone.utc) - timedelta(hours=1)).strftime("%Y-%m-%dT%H:%M:%SZ")
        chain = [{"id": e["id"], "provider": e["provider"], "model": e["model"], "enabled": e["enabled"],
                  "paused": (cool.get(e["id"]) or {}).get("reason")} for e in get_chain(db)]
        last_ok = db.one("SELECT at, provider_id, model FROM llm_calls WHERE ok=1 ORDER BY id DESC LIMIT 1")
        hour = db.one("SELECT COUNT(*) calls, COALESCE(SUM(ok),0) ok FROM llm_calls WHERE at>=?", (since,))
        active = [e for e in chain if e["enabled"] and not e["paused"]]
        return {"enabled": any(e["enabled"] for e in chain), "ready": bool(active), "chain": chain,
                "last_ok": last_ok, "last_hour": hour}

    @app.post("/api/jobs/{job_id}/analyze")
    def job_analyze(job_id: int, s: dict = Depends(operator)) -> dict:
        from ..ai import analyze_job
        from ..llm import LLMError
        try:
            out = analyze_job(db, vault, job_id, force=True)
        except LLMError as exc:
            raise bad(exc)
        except ValueError as exc:
            raise HTTPException(404, str(exc))
        rescore_all(db)
        return out

    @app.put("/api/admin/apis/{name}")
    def admin_api_save(name: str, body: dict, s: dict = Depends(admin)) -> dict:
        if name not in API_CONNECTIONS:
            raise HTTPException(404, "unknown API")
        for field in API_CONNECTIONS[name]["fields"]:
            value = str(body.get(field["name"]) or "").strip()
            if value:
                vault.put(f"api:{name}_{field['name']}", name, value[:500], s["username"])
        return api_status(name)

    @app.delete("/api/admin/apis/{name}")
    def admin_api_forget(name: str, s: dict = Depends(admin)) -> dict:
        if name not in API_CONNECTIONS:
            raise HTTPException(404, "unknown API")
        for field in API_CONNECTIONS[name]["fields"]:
            vault.delete(f"api:{name}_{field['name']}", s["username"])
        return api_status(name)

    @app.post("/api/admin/apis/{name}/test")
    def admin_api_test(name: str, s: dict = Depends(admin)) -> dict:
        from ..discovery.adapters import FetchError, fetch_source
        test_sources = {"adzuna": ("adzuna", "developer@in"), "startupjobs": ("startupjobs", "developer@in"),
                        "himalayas": ("himalayas", "developer")}
        if name not in test_sources:
            raise HTTPException(404, "unknown API")
        try:
            jobs, _, _ = fetch_source(*test_sources[name])
        except FetchError as exc:
            if name == "adzuna" and ("401" in str(exc) or "403" in str(exc)):
                raise HTTPException(400, "Adzuna rejected the application ID or key — check both values in your Adzuna account")
            if name == "startupjobs" and ("401" in str(exc) or "403" in str(exc)):
                raise HTTPException(400, "Startup Jobs rejected the API key — check it in your Startup Jobs account")
            if name == "himalayas" and ("401" in str(exc) or "403" in str(exc)):
                raise HTTPException(400, "Himalayas rejected the API key — check it in your Himalayas account")
            raise bad(exc)
        place = " in India" if name != "himalayas" else ""
        return {"ok": True, "message": f"Connected: {len(jobs)} sample jobs returned for 'developer'{place}"}

    @app.put("/api/admin/mail-oauth")
    def admin_mail_oauth(body: dict, s: dict = Depends(admin)) -> dict:
        saved = json.loads((db.one("SELECT value FROM settings WHERE key='mail.oauth'") or {"value": "{}"})["value"])
        for provider in ("gmail", "microsoft"):
            if provider not in body:
                continue
            value = str(body.get(provider) or "").strip()[:300]
            if value and not all(c.isalnum() or c in "-_." for c in value):
                raise HTTPException(400, f"{provider} client ID contains unexpected characters")
            saved[provider] = value
            mail.client_ids[provider] = value
            secret = str(body.get(f"{provider}_secret") or "").strip()
            if secret:
                if len(secret) > 500 or any(c.isspace() for c in secret):
                    raise HTTPException(400, f"{provider} client secret looks invalid")
                vault.put(f"mail:client_secret:{provider}", provider, secret, s["username"])
        db.execute("INSERT INTO settings (key, value, updated_at, updated_by) VALUES ('mail.oauth',?,?,?) ON CONFLICT(key) "
                   "DO UPDATE SET value=excluded.value, updated_at=excluded.updated_at, updated_by=excluded.updated_by",
                   (json.dumps(saved), now_iso(), s["username"]))
        db.audit(s["username"], "mail.oauth.configure", "mail", "", json.dumps({p: bool(v) for p, v in saved.items()}))
        return {"ok": True}

    @app.post("/api/cover-letters/{cid}/polish")
    def cover_letter_polish(cid: int, s: dict = Depends(operator)) -> dict:
        from ..cover import polish_cover_letter
        from ..llm import LLMError
        try:
            return polish_cover_letter(db, vault, cid, s["username"])
        except LLMError as exc:
            raise bad(exc)
        except ValueError as exc:
            raise HTTPException(404, str(exc))

    def workspace_credential(name: str) -> bool:
        return (name.startswith(("llm:", "api:", "mail:client_secret:")) or
                name in {"cloud", "apollo", "cloud:service_key", "apollo:api_key", "linkedin:client_secret"} or
                name.startswith("cloud:") or name.startswith("apollo:"))

    def owns_credential(name: str, uid: int) -> bool:
        parts = name.split(":")
        return (name in {f"github:{uid}", f"linkedin:{uid}"} or
                (len(parts) == 3 and parts[0] == "mail" and parts[1] != "client_secret" and parts[2] == str(uid)))

    def check_credential_access(name: str, s: dict) -> None:
        if s["role"] == "admin":
            return
        if workspace_credential(name) or not owns_credential(name, s["owner_id"]):
            raise HTTPException(404, "not found")

    @app.get("/api/credentials")
    def credentials(s: dict = Depends(viewer)) -> list:
        items = vault.list()
        if s["role"] == "admin" and not s.get("view_as"):
            return items
        return [item for item in items if not workspace_credential(item["name"]) and owns_credential(item["name"], s["owner_id"])]

    @app.put("/api/credentials/{name}")
    def put_credential(name: str, body: dict, s: dict = Depends(viewer)) -> dict:
        check_credential_access(name, s)
        secret = str(body.get("secret", ""))
        if not secret or len(name) > 100:
            raise HTTPException(400, "name and secret are required")
        vault.put(name, str(body.get("provider", ""))[:100], secret, s["username"])
        return {"ok": True}

    @app.delete("/api/credentials/{name}")
    def delete_credential(name: str, s: dict = Depends(viewer)) -> dict:
        check_credential_access(name, s)
        vault.delete(name, s["username"])
        return {"ok": True}

    # ---------- data browser & SQL console ----------
    def table_names() -> list[str]:
        return [r["name"] for r in db.query("SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%' ORDER BY name")
                if r["name"] not in HIDDEN_TABLES]

    @app.get("/api/data/tables")
    def data_tables(s: dict = Depends(admin)) -> list:
        return [{"name": t, "rows": db.one(f'SELECT COUNT(*) n FROM "{t}"')["n"], "editable": t in EDITABLE_TABLES} for t in table_names()]

    @app.get("/api/data/{table}")
    def data_rows(table: str, limit: int = 50, offset: int = 0, s: dict = Depends(admin)) -> dict:
        if table not in table_names():
            raise HTTPException(404, "unknown table")
        cols = [r["name"] for r in db.query(f'PRAGMA table_info("{table}")')]
        return {"columns": cols, "rows": db.query(f'SELECT rowid AS _rowid, * FROM "{table}" ORDER BY rowid DESC LIMIT ? OFFSET ?', (min(limit, 200), max(offset, 0)))}

    @app.delete("/api/data/{table}/{rowid}")
    def data_delete(table: str, rowid: int, s: dict = Depends(admin)) -> dict:
        if table not in EDITABLE_TABLES:
            raise HTTPException(403, "table is not editable from the console")
        db.execute(f'DELETE FROM "{table}" WHERE rowid=?', (rowid,))
        db.audit(s["username"], "data.delete", table, rowid)
        return {"ok": True}

    @app.post("/api/sql")
    def sql_console(body: dict, s: dict = Depends(admin)) -> dict:
        text = str(body.get("sql", "")).strip().rstrip(";")
        if not text or ";" in text or not text.lower().startswith(("select", "with", "pragma table_info")):
            raise HTTPException(400, "a single read-only SELECT is required")
        conn = connect(config.db_path, readonly=True)

        def authorizer(action, arg1, arg2, dbname, source):
            if action == sqlite3.SQLITE_READ and arg1 in HIDDEN_TABLES:
                return sqlite3.SQLITE_DENY
            if action in (sqlite3.SQLITE_SELECT, sqlite3.SQLITE_READ, sqlite3.SQLITE_FUNCTION, sqlite3.SQLITE_RECURSIVE):
                return sqlite3.SQLITE_OK
            return sqlite3.SQLITE_OK if action == sqlite3.SQLITE_PRAGMA and arg1 == "table_info" else sqlite3.SQLITE_DENY
        conn.set_authorizer(authorizer)
        try:
            cur = conn.execute(text)
            rows = [dict(r) for r in cur.fetchmany(500)]
        except sqlite3.Error as exc:
            raise bad(exc)
        finally:
            conn.close()
        db.audit(s["username"], "sql.run", "sql", "", json.dumps({"sql": text[:500]}))
        return {"columns": list(rows[0].keys()) if rows else [], "rows": rows, "truncated": len(rows) == 500}

    # ---------- settings, users, audit, backups, exports ----------
    @app.get("/api/settings")
    def settings(s: dict = Depends(viewer)) -> list:
        return db.query("SELECT key, value, updated_at, updated_by FROM settings WHERE key NOT IN ('matching.prefs','profile.name','autopilot.config','outreach.daily_cap','outreach.seeded','outreach.mail_user') ORDER BY key")

    @app.put("/api/settings/{key}")
    def put_setting(key: str, body: dict, s: dict = Depends(admin)) -> dict:
        if key not in SETTING_KEYS:
            raise HTTPException(400, f"allowed keys: {sorted(SETTING_KEYS)}")
        db.execute("INSERT INTO settings VALUES (?,?,?,?) ON CONFLICT(key) DO UPDATE SET value=excluded.value,"
                   " updated_at=excluded.updated_at, updated_by=excluded.updated_by",
                   (key, json.dumps(body.get("value")), now_iso(), s["username"]))
        db.audit(s["username"], "setting.update", "setting", key)
        return {"ok": True}

    @app.get("/api/users")
    def users(s: dict = Depends(admin)) -> list:
        return db.query("SELECT id, username, role, disabled, locked_until, created_at, totp_enabled FROM users ORDER BY id")

    @app.post("/api/users")
    def add_user(body: UserIn, s: dict = Depends(admin)) -> dict:
        try:
            return {"id": auth.create_user(body.username, body.password, body.role, s["username"])}
        except (ValueError, sqlite3.IntegrityError) as exc:
            raise bad(exc)

    @app.patch("/api/users/{uid}")
    def patch_user(uid: int, body: dict, s: dict = Depends(admin)) -> dict:
        target = db.one("SELECT role, disabled FROM users WHERE id=?", (uid,))
        if not target:
            raise HTTPException(404, "not found")
        role = body.get("role", target["role"])
        disabled = int(bool(body.get("disabled", target["disabled"])))
        if role not in ("admin", "operator", "viewer"):
            raise HTTPException(400, "invalid role")
        admins_after = db.one("SELECT COUNT(*) n FROM users WHERE role='admin' AND disabled=0 AND id!=?", (uid,))["n"]
        if (role != "admin" or disabled) and admins_after == 0:
            raise HTTPException(400, "cannot remove the last active admin")
        db.execute("UPDATE users SET role=?, disabled=?, failed_logins=0, locked_until=NULL WHERE id=?", (role, disabled, uid))
        if disabled:
            auth.revoke_user_sessions(uid)
        db.audit(s["username"], "user.update", "user", uid, json.dumps({"role": role, "disabled": disabled}))
        return {"ok": True}

    @app.get("/api/audit")
    def audit(q: str = "", limit: int = 100, s: dict = Depends(admin)) -> list:
        return db.query("SELECT * FROM audit_events" + (" WHERE action LIKE ? OR actor LIKE ? OR entity LIKE ?" if q else "")
                        + " ORDER BY id DESC LIMIT ?", ((f"%{q}%",) * 3 if q else ()) + (min(limit, 500),))

    @app.post("/api/backups")
    def make_backup(s: dict = Depends(admin)) -> dict:
        name = f"careeros-{datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%SZ')}.db"
        target = config.backup_dir / name
        src, dst = connect(config.db_path), sqlite3.connect(target)
        try:
            src.backup(dst)
        finally:
            src.close()
            dst.close()
        from ..cloud import backup_created
        outcome = backup_created(db, vault, target, s["username"])
        return {"name": name, "bytes": target.stat().st_size, "cloud_upload": outcome["r2"]}

    @app.get("/api/backups")
    def list_backups(s: dict = Depends(admin)) -> list:
        return [{"name": p.name, "bytes": p.stat().st_size} for p in sorted(config.backup_dir.glob("*.db"), reverse=True)]

    @app.get("/api/backups/{name}")
    def download_backup(name: str, s: dict = Depends(admin)):
        path = (config.backup_dir / Path(name).name)
        if path.suffix != ".db" or not path.exists():
            raise HTTPException(404, "not found")
        db.audit(s["username"], "backup.download", "backup", name)
        return FileResponse(path, filename=path.name)

    @app.get("/api/export/{what}.csv")
    def export_csv(what: str, s: dict = Depends(operator)):
        queries = {"jobs": "SELECT id, title, company, location, provider, status, url, posted_at FROM jobs",
                   "applications": "SELECT a.id, j.title, j.company, a.state, a.approved_by, a.updated_at FROM applications a JOIN jobs j ON j.id=a.job_id AND a.owner_id=current_owner()"}
        if what not in queries:
            raise HTTPException(404, "unknown export")
        rows = db.query(queries[what])
        buf = io.StringIO()
        writer = csv.writer(buf)
        if rows:
            writer.writerow(rows[0].keys())
            for r in rows:
                # prefix formula-looking cells so spreadsheets do not execute them
                writer.writerow([("'" + v) if isinstance(v, str) and v[:1] in "=+-@" else v for v in r.values()])
        return PlainTextResponse(buf.getvalue(), media_type="text/csv")

    # ---------- magic: profile import, autopilot, packs, insights ----------
    def import_with_ai(text: str, source: str, actor: str) -> dict:
        out = import_resume(db, text, source, actor)
        from ..ai import ai_enabled, ai_extract_facts, safe
        if ai_enabled(db):
            out["ai"] = safe(ai_extract_facts, db, vault, text, source, actor)
        return out

    @app.post("/api/profile/import")
    def profile_import(body: dict, s: dict = Depends(operator)) -> dict:
        text = str(body.get("text", ""))
        if len(text.strip()) < 40 or len(text) > 200_000:
            raise HTTPException(400, "paste your resume text (40 to 200000 characters)")
        return import_with_ai(text, str(body.get("source") or "resume import")[:200], s["username"])

    @app.post("/api/profile/import-file")
    async def profile_import_file(request: Request, name: str = Query(default="resume", max_length=200),
                                  s: dict = Depends(operator)) -> dict:
        declared = request.headers.get("content-length")
        if declared and declared.isdigit() and int(declared) > MAX_UPLOAD_BYTES:
            raise HTTPException(413, "the file is larger than 5 MB")
        data = bytearray()
        async for chunk in request.stream():
            data.extend(chunk)
            if len(data) > MAX_UPLOAD_BYTES:
                raise HTTPException(413, "the file is larger than 5 MB")
        try:
            text = extract_text(bytes(data), name)
        except DocumentError as exc:
            raise HTTPException(400, str(exc))
        safe_name = "".join(c for c in name if c.isalnum() or c in " ._-")[:120].strip() or "resume"
        from starlette.concurrency import run_in_threadpool
        return await run_in_threadpool(import_with_ai, text[:200_000], f"uploaded file: {safe_name}", s["username"])

    @app.post("/api/facts/bulk-verify")
    def bulk_verify(body: dict, s: dict = Depends(operator)) -> dict:
        ids = [int(i) for i in body.get("ids", [])][:1000]
        done = 0
        with db.tx() as conn:
            for fid in ids:
                if (conn.execute("SELECT 1 FROM candidate_facts WHERE owner_id=current_owner() AND id=?", (fid,)).fetchone()
                        and conn.execute("SELECT 1 FROM fact_evidence WHERE fact_id=?", (fid,)).fetchone()):
                    done += conn.execute("UPDATE candidate_facts SET status='verified', verified_by=?, verified_at=? "
                                         "WHERE owner_id=current_owner() AND id=? AND status!='verified'",
                                         (s["username"], now_iso(), fid)).rowcount
            db.audit(s["username"], "fact.bulk_verify", "fact", "", json.dumps({"count": done}), conn)
        rescore_all(db)
        return {"verified": done}

    @app.get("/api/profile")
    def profile(s: dict = Depends(viewer)) -> dict:
        return {"name": tenancy.get_setting(db, "profile.name", "")}

    @app.put("/api/profile")
    def put_profile(body: dict, s: dict = Depends(operator)) -> dict:
        tenancy.put_setting(db, "profile.name", str(body.get("name", ""))[:120], s["username"])
        return {"ok": True}

    @app.get("/api/autopilot")
    def autopilot_get(s: dict = Depends(viewer)) -> dict:
        last = db.one("SELECT status, result, finished_at FROM worker_jobs WHERE kind='autopilot' AND owner_id=current_owner() ORDER BY id DESC LIMIT 1")
        sched = db.one("SELECT * FROM schedules WHERE kind='autopilot' LIMIT 1")
        return {"config": get_cfg(db), "last": last, "schedule": sched}

    @app.put("/api/autopilot")
    def autopilot_put(body: dict, s: dict = Depends(admin)) -> dict:
        cfg = {"min_score": max(40, min(100, int(body.get("min_score", 70)))), "max_per_run": max(1, min(50, int(body.get("max_per_run", 10)))),
               "auto_prepare": bool(body.get("auto_prepare", True))}
        tenancy.put_setting(db, "autopilot.config", cfg, s["username"])
        db.audit(s["username"], "autopilot.config", "settings", "autopilot.config")
        if body.get("interval_minutes"):
            minutes = max(15, int(body["interval_minutes"]))
            db.execute("DELETE FROM schedules WHERE kind='autopilot'")
            db.execute("INSERT INTO schedules (name, kind, interval_minutes) VALUES ('autopilot','autopilot',?)", (minutes,))
        elif body.get("interval_minutes") == 0:
            db.execute("DELETE FROM schedules WHERE kind='autopilot'")
        return {"ok": True}

    @app.post("/api/autopilot/run")
    def autopilot_run(s: dict = Depends(operator)) -> dict:
        db.audit(s["username"], "autopilot.run")
        return {"queued": enqueue(db, "autopilot", {})}

    @app.post("/api/jobs/{job_id}/prepare")
    def job_prepare(job_id: int, s: dict = Depends(operator)) -> dict:
        try:
            return prepare(db, job_id, s["username"])
        except (PrepareError, TransitionError) as exc:
            raise bad(exc)

    @app.get("/api/jobs/{job_id}/coverage")
    def job_coverage(job_id: int, s: dict = Depends(viewer)) -> dict:
        job = db.one("SELECT title, description FROM jobs WHERE id=?", (job_id,))
        if not job:
            raise HTTPException(404, "not found")
        return coverage(db, job)

    @app.get("/api/applications/{aid}/pack")
    def pack(aid: int, s: dict = Depends(viewer)) -> dict:
        try:
            return apply_pack(db, aid)
        except PrepareError as exc:
            raise HTTPException(404, str(exc))

    @app.post("/api/applications/{aid}/mark-submitted")
    def mark_submitted(aid: int, body: dict, s: dict = Depends(operator)) -> dict:
        try:
            transition(db, aid, "SUBMITTING", s["username"], "user reports applying manually")
            return transition(db, aid, "SUBMITTED_UNVERIFIED", s["username"], "manual submission recorded by user", evidence=str(body.get("evidence") or "")[:2000] or None)
        except TransitionError as exc:
            if str(exc) in ("application not found", "resume not found"):
                raise HTTPException(404, "not found")
            raise bad(exc)

    @app.get("/api/resumes/{rid}/docx")
    def resume_download(rid: int, s: dict = Depends(viewer)) -> Response:
        row = db.one("SELECT title, content FROM resume_versions WHERE owner_id=current_owner() AND id=?", (rid,))
        if not row:
            raise HTTPException(404, "not found")
        safe = "".join(c for c in row["title"] if c.isalnum() or c in " -_")[:60].strip() or "resume"
        content = json.loads(row["content"])
        # Re-validate on export: facts may have been rejected or edited since the version was saved.
        check = validate_resume(db, content)
        if not check["valid"]:
            raise HTTPException(409, {"message": "resume no longer passes evidence validation", "problems": check["problems"]})
        return Response(resume_docx(db, content), media_type="application/vnd.openxmlformats-officedocument.wordprocessingml.document",
                        headers={"Content-Disposition": f'attachment; filename="{safe}.docx"'})

    @app.get("/api/insights")
    def insights_get(s: dict = Depends(viewer)) -> dict:
        return insights(db)

    @app.get("/")
    def index() -> FileResponse:
        return FileResponse(STATIC / "index.html")

    app.mount("/static", StaticFiles(directory=STATIC), name="static")
    return app
