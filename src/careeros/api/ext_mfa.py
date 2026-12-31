"""Two-step verification (TOTP) routes: self-service enrolment, sign-in completion and admin reset."""
from __future__ import annotations

import os
import threading
import time

from fastapi import Depends, FastAPI, HTTPException, Request, Response

from ..mfa import MfaError, TwoFactor
from ..runtime import secure_cookies
from ..security import verify_password

IP_WINDOW_SECONDS = 600
IP_MAX_FAILURES = 20


def register(app: FastAPI, ctx: dict) -> None:
    db, auth, viewer, admin = ctx["db"], ctx["auth"], ctx["viewer"], ctx["admin"]
    session_cookie, mfa_cookie = ctx["session_cookie"], ctx["mfa_cookie"]
    two = TwoFactor(db, ctx["vault"], auth)
    app.state.two_factor = two
    ip_failures: dict[str, list[float]] = {}
    lock = threading.Lock()

    def fail(exc: MfaError) -> HTTPException:
        return HTTPException(exc.status_code, str(exc))

    def code_of(body: dict) -> str:
        return str(body.get("code", ""))[:64]

    def reauth(user_id: int, password: str) -> dict:
        """Re-check the password the user signs in with: the local password, or for Supabase-provisioned
        accounts (whose local password is random and unknown to them) the Supabase password for the same email."""
        user = db.one("SELECT * FROM users WHERE id=?", (user_id,))
        if not user:
            raise HTTPException(404, "not found")
        if two.is_locked(user):
            raise HTTPException(429, "too many attempts; try again later")
        password = str(password or "")[:256]
        ok = bool(password) and verify_password(password, user["password_hash"])
        registry = getattr(app.state, "cloud_registry", None)
        if not ok and password and registry is not None and "@" in user["username"] and registry.is_enabled("supabase"):
            email, _why = registry.supabase_login_check(user["username"], password)
            ok = bool(email) and email == user["username"].strip().lower()
        if not ok:
            two.register_failure(user, "2fa.reauth_failed")
            raise HTTPException(400, "current password is incorrect")
        return user

    @app.get("/api/me/2fa")
    def mfa_status(s: dict = Depends(viewer)) -> dict:
        return two.status(s["id"])

    @app.post("/api/me/2fa/enroll")
    def mfa_enroll(body: dict, s: dict = Depends(viewer)) -> dict:
        reauth(s["id"], body.get("password", ""))
        try:
            return two.begin(s["id"])
        except MfaError as exc:
            raise fail(exc)

    @app.post("/api/me/2fa/confirm")
    def mfa_confirm(body: dict, s: dict = Depends(viewer)) -> dict:
        try:
            return {"enabled": True, "recovery_codes": two.confirm(s["id"], code_of(body))}
        except MfaError as exc:
            raise fail(exc)

    @app.post("/api/me/2fa/disable")
    def mfa_disable(body: dict, s: dict = Depends(viewer)) -> dict:
        reauth(s["id"], body.get("password", ""))
        try:
            two.disable(s["id"], code_of(body))
        except MfaError as exc:
            raise fail(exc)
        return {"enabled": False}

    @app.post("/api/me/2fa/recovery-codes")
    def mfa_regenerate(body: dict, s: dict = Depends(viewer)) -> dict:
        try:
            return {"recovery_codes": two.regenerate(s["id"], code_of(body))}
        except MfaError as exc:
            raise fail(exc)

    @app.post("/api/users/{uid}/2fa/reset")
    def mfa_admin_reset(uid: int, s: dict = Depends(admin)) -> dict:
        if not two.reset(uid, s["username"]):
            raise HTTPException(404, "not found")
        return {"ok": True}

    @app.post("/api/login/totp")
    def login_totp(body: dict, request: Request, response: Response) -> dict:
        ip = request.client.host if request.client else "unknown"
        now = time.time()
        with lock:
            recent = [t for t in ip_failures.get(ip, []) if t > now - IP_WINDOW_SECONDS]
            ip_failures[ip] = recent
            if len(recent) >= IP_MAX_FAILURES:
                raise HTTPException(429, "too many attempts; wait a few minutes and sign in again")
        try:
            result = two.complete(request.cookies.get(mfa_cookie), code_of(body))
        except MfaError as exc:
            with lock:
                ip_failures.setdefault(ip, []).append(now)
            raise fail(exc)
        response.delete_cookie(mfa_cookie, path="/api/login/totp")
        response.set_cookie(session_cookie, result["token"], httponly=True, samesite="strict", max_age=12 * 3600, path="/",
                            secure=secure_cookies())
        return {"user": result["user"], "csrf": result["csrf"]}
