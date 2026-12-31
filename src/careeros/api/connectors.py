"""Routes for Email (full access), GitHub, LinkedIn and the AI assistant.

Writes that leave CareerOS (send, publish, commit, profile edits) require the operator role, an explicit
``confirm: true`` from the UI's review step, and are audited without message content.
"""
from __future__ import annotations

import json
import os
from email.utils import parseaddr
from urllib.parse import quote
from email.utils import getaddresses
from fastapi import Depends, FastAPI, HTTPException, Query, Request, Response
from fastapi.responses import PlainTextResponse, RedirectResponse

from ..db import Database
from ..github import GitHubAuthError, GitHubError, GitHubNotFound, GitHubService
from ..linkedin import LinkedInError, LinkedInService
from ..mail import MailError, MailService
from ..security import Vault
from ..util import now_iso

SECRET_NAME = "linkedin:client_secret"


def _setting(db: Database, key: str) -> dict:
    row = db.one("SELECT value FROM settings WHERE key=?", (key,))
    try:
        return json.loads(row["value"]) if row else {}
    except ValueError:
        return {}


def _save_setting(db: Database, key: str, value: dict, actor: str) -> None:
    db.execute("INSERT INTO settings (key, value, updated_at, updated_by) VALUES (?,?,?,?) ON CONFLICT(key) "
               "DO UPDATE SET value=excluded.value, updated_at=excluded.updated_at, updated_by=excluded.updated_by",
               (key, json.dumps(value), now_iso(), actor))


def _uid(s: dict) -> int:
    """The signed-in user's own id for mailbox and connector access; an admin viewing as another user never reaches it."""
    if s.get("owner_id", s["id"]) != s["id"]:
        raise HTTPException(403, "not available while viewing another user's workspace")
    return s["id"]


def _viewed(s: dict) -> int:
    return s.get("owner_id", s["id"])


def _client_id(value: object) -> str:
    value = str(value or "").strip()[:300]
    if value and not all(c.isalnum() or c in "-_." for c in value):
        raise HTTPException(400, "client ID contains unexpected characters")
    return value


def _confirm(body: dict) -> None:
    if body.get("confirm") is not True:
        raise HTTPException(400, "review the content and confirm before CareerOS acts on your account")


def _recipients(value: object) -> list[str]:
    """Accept comma lists and 'Name <address>' forms (a reply's sender header); keep only bare addresses."""
    if isinstance(value, str):
        value = value.replace(";", ",").split(",")
    out: list[str] = []
    for item in value or []:
        text = str(item).strip()
        if not text:
            continue
        parsed = [addr for _name, addr in getaddresses([text]) if addr]
        out.extend(parsed or [text])
    return out


def register_connectors(app: FastAPI, db: Database, vault: Vault, mail: MailService, viewer, operator, admin,
                        redirect_base: str) -> tuple[GitHubService, LinkedInService]:
    github = GitHubService(vault, _setting(db, "github.oauth").get("client_id") or os.environ.get("CAREEROS_GITHUB_CLIENT_ID", ""))
    linkedin = LinkedInService(vault, _setting(db, "linkedin.oauth").get("client_id")
                               or os.environ.get("CAREEROS_LINKEDIN_CLIENT_ID", ""), redirect_base)
    app.state.github, app.state.linkedin = github, linkedin

    def fail(exc: Exception) -> HTTPException:
        return HTTPException(getattr(exc, "status_code", 400), str(exc)[:500])

    def ai(fn, *args, **kwargs) -> dict:
        from ..llm import LLMError
        try:
            return fn(db, vault, *args, **kwargs)
        except (LLMError, ValueError) as exc:
            raise HTTPException(400, str(exc)[:500])

    # ---------- Email: full access ----------
    @app.get("/api/mail/{provider}/messages")
    def mail_messages(provider: str, folder: str = "inbox", q: str = Query(default="", max_length=300),
                      limit: int = Query(default=25, ge=1, le=50), page: str = Query(default="", max_length=2000),
                      s: dict = Depends(viewer)) -> dict:
        try:
            return mail.messages(provider, _uid(s), folder=folder, query=q, limit=limit, page_token=page or None)
        except MailError as exc:
            raise fail(exc)

    @app.get("/api/mail/{provider}/message")
    def mail_message(provider: str, id: str = Query(min_length=1, max_length=1000), s: dict = Depends(viewer)) -> dict:
        try:
            return mail.message(provider, _uid(s), id)
        except MailError as exc:
            raise fail(exc)

    def _mail_write(provider: str, body: dict, s: dict, draft: bool) -> dict:
        to, cc = _recipients(body.get("to")), _recipients(body.get("cc"))
        args = dict(to=to, subject=str(body.get("subject") or ""), body=str(body.get("body") or ""), cc=cc,
                    reply_to_id=str(body.get("reply_to_id") or "") or None)
        try:
            out = (mail.create_draft if draft else mail.send)(provider, _uid(s), **args)
        except MailError as exc:
            raise fail(exc)
        except ValueError as exc:
            raise HTTPException(400, str(exc)[:300])
        db.audit(s["username"], "mail.draft" if draft else "mail.send", "mail", provider,
                 json.dumps({"recipients": len(to) + len(cc), "reply": bool(args["reply_to_id"]),
                             "ai_assisted": bool(body.get("ai_assisted"))}))
        return out

    @app.post("/api/mail/{provider}/send")
    def mail_send(provider: str, body: dict, s: dict = Depends(operator)) -> dict:
        _confirm(body)
        return _mail_write(provider, body, s, draft=False)

    @app.post("/api/mail/{provider}/draft")
    def mail_draft(provider: str, body: dict, s: dict = Depends(operator)) -> dict:
        return _mail_write(provider, body, s, draft=True)

    @app.post("/api/mail/{provider}/modify")
    def mail_modify(provider: str, body: dict, s: dict = Depends(operator)) -> dict:
        ids = body.get("ids") or ([body["id"]] if body.get("id") else [])
        action = str(body.get("action") or "")
        if not ids or len(ids) > 50:
            raise HTTPException(400, "select between 1 and 50 messages")
        done, errors = 0, []
        for mid in ids:
            try:
                mail.modify(provider, _uid(s), str(mid), action)
                done += 1
            except MailError as exc:
                if exc.status_code in (400, 403, 409):
                    raise fail(exc)
                errors.append(str(exc)[:200])
        db.audit(s["username"], "mail.modify", "mail", provider, json.dumps({"action": action, "count": done}))
        return {"ok": not errors, "done": done, "errors": errors[:5]}

    @app.post("/api/mail/{provider}/ai/reply")
    def mail_ai_reply(provider: str, body: dict, s: dict = Depends(operator)) -> dict:
        from ..assist import mail_reply
        try:
            message = mail.message(provider, _uid(s), str(body.get("id") or ""))
        except MailError as exc:
            raise fail(exc)
        out = ai(mail_reply, message, str(body.get("instruction") or ""), str(body.get("tone") or "professional"))
        sender_email = message.get("sender_email") or parseaddr(str(message.get("sender") or ""))[1]
        return {**out, "to": [sender_email or ""], "reply_to_id": message["id"]}

    @app.post("/api/mail/ai/compose")
    def mail_ai_compose(body: dict, s: dict = Depends(operator)) -> dict:
        from ..assist import mail_compose
        return ai(mail_compose, str(body.get("instruction") or ""), str(body.get("to") or ""),
                  str(body.get("tone") or "professional"))

    @app.post("/api/mail/{provider}/ai/triage")
    def mail_ai_triage(provider: str, body: dict, s: dict = Depends(operator)) -> dict:
        from ..assist import mail_triage
        try:
            listing = mail.messages(provider, _uid(s), folder=str(body.get("folder") or "inbox"), limit=25)
        except MailError as exc:
            raise fail(exc)
        return ai(mail_triage, listing["messages"])

    # ---------- GitHub ----------
    @app.get("/api/github/status")
    def github_status(s: dict = Depends(viewer)) -> dict:
        return github.status(_viewed(s))

    @app.post("/api/github/token")
    def github_token(body: dict, s: dict = Depends(operator)) -> dict:
        try:
            out = github.connect_token(_uid(s), str(body.get("token") or ""), s["username"])
        except GitHubError as exc:
            raise fail(exc)
        db.audit(s["username"], "github.connect", "github", out.get("login") or "", json.dumps({"kind": "token"}))
        return out

    @app.post("/api/github/device/start")
    def github_device_start(body: dict | None = None, s: dict = Depends(operator)) -> dict:
        scope = "read:user user repo" if (body or {}).get("private_repos") else "read:user user public_repo"
        try:
            return github.device_start(_uid(s), s["username"], scope=scope)
        except GitHubError as exc:
            raise fail(exc)

    @app.post("/api/github/device/poll")
    def github_device_poll(body: dict, s: dict = Depends(operator)) -> dict:
        try:
            out = github.device_poll(_uid(s), str(body.get("handle") or ""))
        except GitHubError as exc:
            raise fail(exc)
        if out.get("status") == "connected":
            db.audit(s["username"], "github.connect", "github", "", json.dumps({"kind": "oauth"}))
        return out

    @app.delete("/api/github/connection")
    def github_disconnect(s: dict = Depends(operator)) -> dict:
        github.disconnect(_uid(s), s["username"])
        return {"ok": True}

    @app.get("/api/github/profile")
    def github_profile(s: dict = Depends(viewer)) -> dict:
        try:
            return github.profile(_uid(s))
        except GitHubAuthError as exc:
            if "rejected the token" in str(exc).casefold():
                github.mark_needs_reconnect(_uid(s), s["username"])
            raise fail(exc)
        except GitHubError as exc:
            raise fail(exc)

    @app.patch("/api/github/profile")
    def github_profile_update(body: dict, s: dict = Depends(operator)) -> dict:
        _confirm(body)
        fields = {k: v for k, v in body.items() if k != "confirm"}
        try:
            out = github.update_profile(_uid(s), fields)
        except GitHubError as exc:
            raise fail(exc)
        except ValueError as exc:
            raise HTTPException(400, str(exc)[:300])
        db.audit(s["username"], "github.profile.update", "github", out.get("login") or "", json.dumps(sorted(fields)))
        return out

    @app.get("/api/github/repos")
    def github_repos(limit: int = Query(default=50, ge=1, le=500), s: dict = Depends(viewer)) -> list:
        try:
            return github.repos(_uid(s), limit)
        except GitHubError as exc:
            raise fail(exc)

    def _split_repo(full: str) -> tuple[str, str]:
        owner, _, repo = str(full or "").partition("/")
        if not owner or not repo:
            raise HTTPException(400, "repository must be owner/name")
        return owner, repo

    @app.get("/api/github/readme")
    def github_readme(repo: str, s: dict = Depends(viewer)) -> dict:
        try:
            return {"readme": github.readme(_uid(s), *_split_repo(repo))}
        except GitHubError as exc:
            raise fail(exc)

    @app.get("/api/github/profile-readme")
    def github_profile_readme(s: dict = Depends(viewer)) -> dict:
        try:
            return github.profile_readme(_uid(s))
        except GitHubError as exc:
            raise fail(exc)

    @app.put("/api/github/readme")
    def github_readme_save(body: dict, s: dict = Depends(operator)) -> dict:
        """Commit README.md to a repository; for the profile README the <login>/<login> repo is created if missing."""
        _confirm(body)
        content = str(body.get("content") or "")
        message = str(body.get("message") or "Update README via CareerOS")[:200]
        try:
            if body.get("profile"):
                info = github.profile_readme(_uid(s))
                owner, repo = info["owner"], info["repo"]
                if not info.get("exists"):
                    github.create_repo(_uid(s), repo, "My GitHub profile README", private=False, auto_init=True)
                    info = github.profile_readme(_uid(s))
                current = info.get("readme")
            else:
                owner, repo = _split_repo(body.get("repo"))
                current = github.readme(_uid(s), owner, repo)
            path = (current or {}).get("path") or "README.md"
            out = github.put_file(_uid(s), owner, repo, path, content, message, sha=(current or {}).get("sha"))
        except GitHubError as exc:
            raise fail(exc)
        except ValueError as exc:
            raise HTTPException(400, str(exc)[:300])
        db.audit(s["username"], "github.readme.commit", "github", f"{owner}/{repo}",
                 json.dumps({"bytes": len(content.encode()), "ai_assisted": bool(body.get("ai_assisted"))}))
        return out

    @app.patch("/api/github/repos")
    def github_repo_update(body: dict, s: dict = Depends(operator)) -> dict:
        _confirm(body)
        owner, repo = _split_repo(body.get("repo"))
        result: dict = {"repo": f"{owner}/{repo}"}
        try:
            if "description" in body or "homepage" in body:
                result["repo_info"] = github.update_repo(_uid(s), owner, repo, description=body.get("description"),
                                                         homepage=body.get("homepage"))
            if "topics" in body:
                result["topics"] = github.set_topics(_uid(s), owner, repo, list(body.get("topics") or []))
        except GitHubError as exc:
            raise fail(exc)
        except ValueError as exc:
            raise HTTPException(400, str(exc)[:300])
        db.audit(s["username"], "github.repo.update", "github", f"{owner}/{repo}",
                 json.dumps(sorted(k for k in body if k in ("description", "homepage", "topics"))))
        return result

    @app.post("/api/github/ai/optimize")
    def github_ai_optimize(body: dict, s: dict = Depends(operator)) -> dict:
        from ..assist import github_optimize
        try:
            profile = github.profile(_uid(s))
            repos = github.repos(_uid(s), 50)
            info = github.profile_readme(_uid(s))
        except GitHubError as exc:
            raise fail(exc)
        readme = ((info or {}).get("readme") or {}).get("content") or ""
        return {**ai(github_optimize, profile, repos, readme, str(body.get("goal") or "")),
                "current": {"bio": profile.get("bio"), "profile_readme": readme, "profile_repo_exists": info.get("exists")}}

    # ---------- LinkedIn ----------
    @app.get("/api/linkedin/status")
    def linkedin_status(request: Request, s: dict = Depends(viewer)) -> dict:
        from ..runtime import redirect_diagnostics
        from urllib.parse import urlsplit
        host = request.headers.get("x-forwarded-host") or request.headers.get("host", "")
        port = urlsplit(linkedin.redirect_base).port or 8765
        return {**linkedin.status(_viewed(s)), "redirect_uri": linkedin.redirect_uri,
                "current_host": request.headers.get("host", ""),
                "diagnostics": redirect_diagnostics(linkedin.redirect_base, port, host)}

    @app.post("/api/linkedin/connect")
    def linkedin_connect(s: dict = Depends(operator)) -> dict:
        try:
            return {"authorization_url": linkedin.begin_authorization(_uid(s), s["username"])}
        except LinkedInError as exc:
            raise fail(exc)

    @app.get("/api/linkedin/oauth/callback")
    def linkedin_callback(request: Request) -> Response:
        state = request.query_params.get("state", "")
        provider_error = request.query_params.get("error_description") or request.query_params.get("error")
        if provider_error:
            linkedin.cancel_authorization(state)
            message = "LinkedIn sign-in was cancelled" if provider_error in ("access_denied", "user_cancelled") else provider_error
            return RedirectResponse(f"/#linkedin?error={quote(message[:300], safe='')}", status_code=303)
        try:
            linkedin.complete_authorization(state, request.query_params.get("code", ""))
        except LinkedInError as exc:
            return RedirectResponse(f"/#linkedin?error={quote(str(exc)[:300], safe='')}", status_code=303)
        return RedirectResponse("/#linkedin", status_code=303)

    @app.delete("/api/linkedin/connection")
    def linkedin_disconnect(s: dict = Depends(operator)) -> dict:
        linkedin.disconnect(_uid(s), s["username"])
        return {"ok": True}

    @app.post("/api/linkedin/refresh")
    def linkedin_refresh(s: dict = Depends(operator)) -> dict:
        try:
            linkedin.me(_uid(s))
        except LinkedInError as exc:
            raise fail(exc)
        return linkedin.status(_uid(s))

    @app.post("/api/linkedin/post")
    def linkedin_publish(body: dict, s: dict = Depends(operator)) -> dict:
        _confirm(body)
        try:
            out = linkedin.create_post(_uid(s), str(body.get("text") or ""), str(body.get("visibility") or "PUBLIC"))
        except LinkedInError as exc:
            raise fail(exc)
        db.audit(s["username"], "linkedin.post", "linkedin", out.get("id") or "",
                 json.dumps({"chars": len(str(body.get("text") or "")), "visibility": body.get("visibility") or "PUBLIC",
                             "ai_assisted": bool(body.get("ai_assisted"))}))
        return out

    @app.post("/api/linkedin/ai/optimize")
    def linkedin_ai_optimize(body: dict, s: dict = Depends(operator)) -> dict:
        from ..assist import linkedin_optimize
        return ai(linkedin_optimize, str(body.get("target_role") or ""))

    @app.post("/api/linkedin/ai/post")
    def linkedin_ai_post(body: dict, s: dict = Depends(operator)) -> dict:
        from ..assist import linkedin_post
        return ai(linkedin_post, str(body.get("topic") or ""), str(body.get("tone") or "professional"))

    # ---------- Assistant ----------
    @app.post("/api/assistant/plan")
    def assistant_plan(body: dict, s: dict = Depends(operator)) -> dict:
        from ..assist import plan_actions
        platform = str(body.get("platform") or "")
        context: dict = {}
        try:
            if platform == "mail":
                context["messages"] = mail.messages(str(body.get("provider") or ""), _uid(s),
                                                    folder=str(body.get("folder") or "inbox"), limit=25)["messages"]
            elif platform == "github":
                context = {"profile": github.profile(_uid(s)), "repos": github.repos(_uid(s), 50)}
        except (MailError, GitHubError) as exc:
            raise fail(exc)
        return ai(plan_actions, platform, str(body.get("instruction") or ""), context)

    # ---------- Admin: connector apps ----------
    @app.get("/api/admin/connectors")
    def admin_connectors(s: dict = Depends(admin)) -> dict:
        return {"github": {"client_id": github.client_id, "configured": bool(github.client_id)},
                "linkedin": {"client_id": linkedin.client_id, "has_secret": vault.get(SECRET_NAME) is not None,
                             "redirect_uri": linkedin.redirect_uri}}

    @app.put("/api/admin/github-oauth")
    def admin_github_oauth(body: dict, s: dict = Depends(admin)) -> dict:
        github.client_id = _client_id(body.get("client_id"))
        _save_setting(db, "github.oauth", {"client_id": github.client_id}, s["username"])
        db.audit(s["username"], "github.oauth.configure", "github", "", json.dumps({"configured": bool(github.client_id)}))
        return {"ok": True}

    @app.put("/api/admin/linkedin-oauth")
    def admin_linkedin_oauth(body: dict, s: dict = Depends(admin)) -> dict:
        linkedin.client_id = _client_id(body.get("client_id"))
        _save_setting(db, "linkedin.oauth", {"client_id": linkedin.client_id}, s["username"])
        secret = str(body.get("client_secret") or "").strip()
        if secret:
            if len(secret) > 500 or any(c.isspace() for c in secret):
                raise HTTPException(400, "client secret looks invalid")
            vault.put(SECRET_NAME, "linkedin", secret, s["username"])
        db.audit(s["username"], "linkedin.oauth.configure", "linkedin", "",
                 json.dumps({"configured": bool(linkedin.client_id), "secret_updated": bool(secret)}))
        return {"ok": True}

    return github, linkedin
