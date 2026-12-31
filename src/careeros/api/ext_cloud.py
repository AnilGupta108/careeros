from __future__ import annotations

import json
import os
import secrets
import sqlite3
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import urlsplit

from fastapi import Depends, FastAPI, HTTPException, Request, Response
from fastapi.responses import JSONResponse

from .. import __version__, cloud, status
from ..runtime import detect, redirect_base, secure_cookies
from ..util import now_iso


def register(app: FastAPI, ctx: dict) -> None:
    db, vault, config = ctx["db"], ctx["vault"], ctx["config"]
    admin = ctx["admin"]
    registry = cloud.CloudRegistry(db, vault)
    started = datetime.now(timezone.utc)
    app.state.cloud_registry = registry
    app.state.started_at = started

    @app.exception_handler(Exception)
    async def cloud_exception_handler(_request: Request, exc: Exception):
        try:
            app.state.cloud_registry.capture_exception(exc)
        except Exception:
            pass
        return JSONResponse({"detail": "internal server error"}, status_code=500)

    def provision_local(email: str) -> bool:
        """Map a Supabase-verified email to a local account; self-signups get the viewer role, listed emails get admin."""
        access = registry.supabase_access()
        listed_admin = email in access["admin_emails"]
        user = db.one("SELECT id, role FROM users WHERE lower(username)=?", (email,))
        try:
            if user:
                if listed_admin and user["role"] != "admin":
                    db.execute("UPDATE users SET role='admin' WHERE id=?", (user["id"],))
                    db.audit("supabase-login", "user.update", "user", user["id"], json.dumps({"role": "admin", "via": "admin_emails"}))
                return True
            if listed_admin or access["self_signup"]:
                ctx["auth"].create_user(email, secrets.token_urlsafe(32) + "Aa1!", "admin" if listed_admin else "viewer", actor="supabase-signup")
                return True
        except (ValueError, sqlite3.IntegrityError):
            return False
        return False

    @app.get("/api/login/options")
    def login_options() -> dict:
        return {"supabase": registry.is_enabled("supabase"), "signup": registry.is_enabled("supabase") and registry.supabase_access()["self_signup"]}

    @app.post("/api/signup/supabase")
    def signup_supabase(body: dict) -> dict:
        if not registry.supabase_access()["self_signup"]:
            raise HTTPException(403, "self sign-up is turned off")
        try:
            return {"message": registry.supabase_signup(str(body.get("email", "")), str(body.get("password", "")))}
        except ValueError as exc:
            raise HTTPException(400, str(exc))

    @app.get("/api/admin/cloud/supabase-access")
    def get_access(_session: dict = Depends(admin)) -> dict:
        return registry.supabase_access()

    @app.put("/api/admin/cloud/supabase-access")
    def put_access(body: dict, s: dict = Depends(admin)) -> dict:
        emails = [e for e in str(body.get("admin_emails", "")).replace(",", "\n").split() if e]
        result = registry.set_supabase_access(bool(body.get("self_signup")), emails, s["username"])
        db.audit(s["username"], "cloud.supabase_access", "settings", "auth.supabase_access", json.dumps({"self_signup": result["self_signup"], "admins": len(result["admin_emails"])}))
        return result

    @app.post("/api/login/supabase")
    def login_supabase(body: dict, response: Response) -> dict:
        email, why = registry.supabase_login_check(str(body.get("email", "")), str(body.get("password", "")))
        if not email:
            raise HTTPException(401, why)
        result = ctx["auth"].login_external(email) if provision_local(email) else None
        if not result:
            raise HTTPException(401, f"Supabase accepted {email}, but CareerOS access for this email is disabled or not allowed; ask an admin")
        if "mfa_token" in result:
            return ctx["mfa_challenge_response"](response, result["mfa_token"])
        response.set_cookie("careeros_session", result["token"], httponly=True, samesite="strict", max_age=12 * 3600,
                            path="/", secure=secure_cookies())
        return {"user": result["user"], "csrf": result["csrf"]}

    @app.get("/api/admin/cloud")
    def cloud_status(_session: dict = Depends(admin)) -> dict:
        return registry.public_status()

    @app.get("/api/admin/cloud/deployment")
    def deployment_status(_session: dict = Depends(admin)) -> dict:
        files = sorted(config.backup_dir.glob("*.db"), key=lambda p: p.stat().st_mtime, reverse=True)
        backup = None
        if files:
            path = files[0]
            row = db.one("SELECT value FROM settings WHERE key='cloud.backup_status'")
            try:
                saved = json.loads(row["value"]) if row else {}
            except (ValueError, TypeError):
                saved = {}
            matches = saved.get("name") == path.name
            backup = {"name": path.name, "bytes": path.stat().st_size,
                      "at": datetime.fromtimestamp(path.stat().st_mtime, timezone.utc).isoformat(),
                      "local_result": saved.get("local", "present; result not recorded") if matches else "present; result not recorded",
                      "r2_result": saved.get("r2", "not recorded") if matches else "not recorded",
                      "r2_failure_reason": saved.get("reason") if matches else None}
        try:
            db_bytes = Path(config.db_path).stat().st_size
        except OSError:
            db_bytes = None
        worker = ctx["worker"]
        worker_health = status.live_status(db, worker=worker)["agent"]
        base = config.mail_redirect_base or f"http://127.0.0.1:{config.port}"
        booted = getattr(app.state, "started_at", started)
        deployment = detect()
        source = redirect_base(config.port)[1]
        hints = []
        if deployment.cloud and urlsplit(base).scheme.lower() != "https":
            hints.append("Set CAREEROS_MAIL_REDIRECT_BASE to your https public origin (e.g. https://<app>.up.railway.app).")
        if deployment.cloud and not secure_cookies():
            hints.append("Set CAREEROS_SECURE_COOKIES=1 so session cookies are only sent over HTTPS.")
        return {"version": __version__, "uptime_seconds": max(0, int((datetime.now(timezone.utc) - booted).total_seconds())),
                "database_bytes": db_bytes, "worker": worker_health,
                "secure_cookies": secure_cookies(), "deployment": deployment.public(),
                "redirect_base": base, "redirect_base_source": source, "fix_hints": hints,
                "redirect_base_https": urlsplit(base).scheme.lower() == "https", "last_backup": backup}

    @app.put("/api/admin/cloud/providers/{name}")
    def provider_configure(name: str, body: dict, s: dict = Depends(admin)) -> dict:
        try:
            result = registry.configure(name, body, s["username"])
        except ValueError as exc:
            raise HTTPException(400, str(exc))
        db.audit(s["username"], "cloud.configure", "cloud_provider", name,
                 json.dumps({"fields_saved": sorted(k for k, v in body.items() if k != "secret_access_key" and k != "api_key" and k != "anon_key" and k != "dsn" and v)}))
        return result

    @app.post("/api/admin/cloud/providers/{name}/enabled")
    def provider_enabled(name: str, body: dict, s: dict = Depends(admin)) -> dict:
        if not isinstance(body.get("enabled"), bool):
            raise HTTPException(400, "enabled must be a boolean")
        try:
            result = registry.enable(name, body["enabled"], s["username"])
        except ValueError as exc:
            raise HTTPException(400, str(exc))
        db.audit(s["username"], "cloud.enable" if body.get("enabled") else "cloud.disable", "cloud_provider", name)
        return result

    @app.post("/api/admin/cloud/health-all")
    def health_all(_session: dict = Depends(admin)) -> dict:
        out = {}
        for name, p in registry.public_status()["providers"].items():
            if p["configured"]:
                out[name] = registry.health(name)
        return {"checked": out, "providers": registry.public_status()["providers"]}

    @app.post("/api/admin/cloud/supabase-auth-test")
    def supabase_auth_test(body: dict, _session: dict = Depends(admin)) -> dict:
        if not registry.is_enabled("supabase"):
            raise HTTPException(400, "enable the Supabase card first")
        email, why = registry.supabase_login_check(str(body.get("email", "")), str(body.get("password", "")))
        if not email:
            return {"ok": False, "reason": why}
        local = db.one("SELECT 1 AS x FROM users WHERE lower(username)=?", (email,))
        access = registry.supabase_access()
        return {"ok": True, "email": email,
                "reason": ("Supabase accepted the login; local account exists" if local else
                           "Supabase accepted the login; a local account will be created on first sign-in as "
                           + ("admin" if email in access["admin_emails"] else "viewer" if access["self_signup"] else "NONE (self sign-up is off, so access is refused)"))}

    @app.post("/api/admin/cloud/providers/{name}/health")
    def provider_health(name: str, body: dict | None = None, s: dict = Depends(admin)) -> dict:
        body = body or {}
        if body.get("send_test_event") and body.get("confirm") is not True:
            raise HTTPException(400, "confirm before sending a Sentry test event")
        try:
            result = registry.health(name, send_test_event=bool(body.get("send_test_event")))
        except ValueError as exc:
            raise HTTPException(400, str(exc))
        db.audit(s["username"], "cloud.health", "cloud_provider", name,
                 json.dumps({"ok": result["ok"], "sent_test_event": bool(body.get("send_test_event"))}))
        return result

    @app.post("/api/admin/cloud/kill-switch")
    def cloud_kill_switch(body: dict, s: dict = Depends(admin)) -> dict:
        if not isinstance(body.get("disabled"), bool):
            raise HTTPException(400, "disabled must be a boolean")
        disabled = body["disabled"]
        registry.kill_switch(s["username"], enabled=disabled)
        db.audit(s["username"], "cloud.kill_switch", "cloud", "all", json.dumps({"disabled": disabled}))
        return {"kill_switch": registry.killed(), "providers": registry.public_status()["providers"]}

    @app.post("/api/admin/cloud/send-test-email")
    def send_test_email(body: dict, s: dict = Depends(admin)) -> dict:
        if body.get("confirm") is not True:
            raise HTTPException(400, "confirm before sending an email")
        to = str(body.get("to") or "").strip()[:254]
        if not to or "@" not in to or "\r" in to or "\n" in to:
            raise HTTPException(400, "a valid recipient email is required")
        try:
            result = registry.send_email(to, "CareerOS test email", "This is a test email requested by a CareerOS administrator.")
        except (ValueError, RuntimeError) as exc:
            raise HTTPException(503, str(exc)[:300])
        except Exception as exc:
            raise HTTPException(503, f"Resend request failed ({type(exc).__name__})")
        db.audit(s["username"], "cloud.email.test", "cloud_provider", "resend", json.dumps({"to": to, "provider_id": result.get("provider_id")}))
        return result

    @app.post("/api/admin/cloud/upload-latest-backup")
    def upload_latest_backup(body: dict, s: dict = Depends(admin)) -> dict:
        if body.get("confirm") is not True:
            raise HTTPException(400, "confirm before uploading a backup")
        files = sorted(config.backup_dir.glob("*.db"), key=lambda p: p.stat().st_mtime, reverse=True)
        if not files:
            raise HTTPException(404, "no local backup exists")
        path = files[0]
        try:
            result = cloud.upload_backup(db, vault, path)
            r2 = "uploaded"
        except Exception as exc:
            result, r2 = {"ok": False, "reason": f"upload failed ({type(exc).__name__})"}, "failed"
        saved = {"name": path.name, "at": now_iso(), "local": "ok", "r2": r2, "bytes": path.stat().st_size}
        if r2 == "failed":
            saved["reason"] = result["reason"]
        db.execute("INSERT INTO settings (key,value,updated_at,updated_by) VALUES ('cloud.backup_status',?,?,?) "
                   "ON CONFLICT(key) DO UPDATE SET value=excluded.value,updated_at=excluded.updated_at,updated_by=excluded.updated_by",
                   (json.dumps(saved), now_iso(), s["username"]))
        db.audit(s["username"], "cloud.backup.upload", "backup", path.name, json.dumps({"result": r2, "bytes": path.stat().st_size}))
        if r2 == "failed":
            raise HTTPException(502, result["reason"])
        return result

