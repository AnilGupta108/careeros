from __future__ import annotations

import base64
import json
import re
from types import SimpleNamespace
from urllib.parse import parse_qs, urlparse

import httpx
import pytest
from fastapi.testclient import TestClient

from careeros.api.app import create_app
from careeros.config import Config

PASSWORD = "correct horse battery"


def _login(app, username):
    client = TestClient(app, base_url="http://testserver")
    result = client.post("/api/login", json={"username": username, "password": PASSWORD})
    assert result.status_code == 200
    client.headers["X-CSRF-Token"] = result.json()["csrf"]
    return client


@pytest.fixture
def connectors(tmp_path):
    config = Config(home=tmp_path, host="127.0.0.1", port=0)
    app = create_app(config, start_worker=False)
    admin = TestClient(app, base_url="http://testserver")
    assert admin.post("/api/setup", json={"username": "admin", "password": PASSWORD}).status_code == 200
    admin = _login(app, "admin")
    assert admin.post("/api/users", json={"username": "operator", "password": PASSWORD, "role": "operator"}).status_code == 200
    assert admin.post("/api/users", json={"username": "viewer", "password": PASSWORD, "role": "viewer"}).status_code == 200
    bundle = SimpleNamespace(app=app, admin=admin, operator=_login(app, "operator"), viewer=_login(app, "viewer"),
                             mail=app.state.mail, db=app.state.db, config=config)
    try:
        yield bundle
    finally:
        for client in (bundle.admin, bundle.operator, bundle.viewer):
            client.close()


def _response(method, url, data=None, status=200, headers=None):
    request = httpx.Request(method, url)
    if status == 204:
        return httpx.Response(status, headers=headers, request=request)
    return httpx.Response(status, json=data if data is not None else {}, headers=headers, request=request)


def _configured(connectors):
    c = connectors.admin
    assert c.put("/api/admin/mail-oauth", json={"gmail": "gmail-client", "microsoft": "ms-client", "gmail_secret": "gmail-private-secret"}).status_code == 200
    assert c.put("/api/admin/github-oauth", json={"client_id": "gh-client"}).status_code == 200
    r = c.put("/api/admin/linkedin-oauth", json={"client_id": "li-client", "client_secret": "li-secret-private"})
    assert r.status_code == 200
    return r


def test_connector_configuration_roles_csrf_and_confirmation(connectors):
    c = connectors
    assert {row["provider"]: row["configured"] for row in c.admin.get("/api/mail/status").json()
            if row["provider"] in ("gmail", "microsoft")} == {"gmail": False, "microsoft": False}
    assert c.admin.get("/api/github/status").json()["configured"] is False
    assert c.admin.get("/api/linkedin/status").json()["configured"] is False

    secret_response = _configured(c)
    assert "li-secret-private" not in secret_response.text
    assert "li-secret-private" not in c.admin.get("/api/admin/connectors").text
    assert "li-secret-private" not in c.admin.get("/api/settings").text
    assert c.admin.get("/api/linkedin/status").json()["configured"] is True
    assert c.admin.get("/api/github/status").json()["configured"] is True
    vault = c.mail.vault
    assert vault.get("linkedin:client_secret") == "li-secret-private"
    audit = " ".join(row["detail"] for row in c.db.query("SELECT detail FROM audit_events"))
    assert "li-secret-private" not in audit

    # Viewer permissions are enforced before provider requests, including all external-write routes.
    viewer = c.viewer
    assert viewer.post("/api/mail/gmail/send", json={"confirm": True}).status_code == 403
    assert viewer.post("/api/mail/gmail/draft", json={}).status_code == 403
    assert viewer.post("/api/mail/gmail/modify", json={"id": "m1", "action": "trash"}).status_code == 403
    assert viewer.post("/api/github/token", json={"token": "x"}).status_code == 403
    assert viewer.post("/api/github/device/start", json={}).status_code == 403
    assert viewer.patch("/api/github/profile", json={"bio": "x", "confirm": True}).status_code == 403
    assert viewer.patch("/api/github/repos", json={"repo": "me/r", "description": "x", "confirm": True}).status_code == 403
    assert viewer.put("/api/github/readme", json={"repo": "me/r", "content": "x", "confirm": True}).status_code == 403
    assert viewer.post("/api/linkedin/connect").status_code == 403
    assert viewer.post("/api/linkedin/post", json={"text": "x", "confirm": True}).status_code == 403

    # Write routes reject missing CSRF, then reject absent confirmation before touching any provider.
    no_csrf = TestClient(c.app, base_url="http://testserver", cookies=c.operator.cookies)
    assert no_csrf.post("/api/github/device/start", json={}).status_code == 403
    assert no_csrf.put("/api/admin/github-oauth", json={"client_id": "x"}).status_code == 403
    assert c.operator.post("/api/mail/gmail/send", json={"to": ["a@b.test"], "subject": "s", "body": "b"}).status_code == 400
    assert c.operator.patch("/api/github/profile", json={"bio": "x"}).status_code == 400
    assert c.operator.patch("/api/github/repos", json={"repo": "me/r", "description": "x"}).status_code == 400
    assert c.operator.put("/api/github/readme", json={"repo": "me/r", "content": "x"}).status_code == 400
    assert c.operator.post("/api/linkedin/post", json={"text": "x"}).status_code == 400


def test_mail_oauth_pkce_storage_and_mailbox_routes(connectors, monkeypatch):
    c = connectors
    _configured(c)
    from careeros import mail as mail_module

    calls = []
    def fake_request(method, url, **kwargs):
        calls.append((method, url, kwargs))
        if "oauth2.googleapis.com/token" in url:
            return _response(method, url, {"access_token": "gmail-access", "refresh_token": "gmail-refresh",
                "expires_in": 3600, "scope": mail_module.GOOGLE_FULL_SCOPE})
        if "login.microsoftonline.com" in url:
            return _response(method, url, {"access_token": "ms-access", "refresh_token": "ms-refresh",
                "expires_in": 3600, "scope": mail_module.MICROSOFT_FULL_SCOPES})
        if "gmail.googleapis.com" in url:
            if method == "GET" and url.endswith("/messages"):
                return _response(method, url, {"messages": [{"id": "m1"}], "nextPageToken": "next"})
            if method == "GET" and "/messages/" in url:
                return _response(method, url, {"id": "m1", "threadId": "t1", "labelIds": ["INBOX", "UNREAD"],
                    "snippet": "safe snippet", "payload": {"headers": [
                        {"name": "From", "value": "Recruiter <hr@example.test>"},
                        {"name": "To", "value": "me@example.test"}, {"name": "Subject", "value": "Interview"},
                        {"name": "Date", "value": "Wed, 23 Dec 2026 10:00:00 +0000"}],
                        "mimeType": "text/plain", "body": {"data": base64.urlsafe_b64encode(b"message text").decode().rstrip("=")}}})
            if method == "POST" and url.endswith("/drafts"):
                return _response(method, url, {"id": "draft-1"})
            if method == "POST" and url.endswith("/send"):
                return _response(method, url, {"id": "sent-1"})
            return _response(method, url, {})
        if "graph.microsoft.com" in url:
            if method == "GET" and ("/mailFolders/" in url or url.endswith("/messages")):
                return _response(method, url, {"value": [{"id": "ms1", "subject": "Graph subject", "isRead": False,
                    "receivedDateTime": "2026-12-23T10:00:00Z", "from": {"emailAddress": {"name": "Recruiter"}},
                    "bodyPreview": "preview"}], "@odata.nextLink": "https://graph.microsoft.com/v1.0/me/messages?page=2"})
            if method == "GET" and "/messages/" in url:
                return _response(method, url, {"id": "ms1", "subject": "Graph subject", "body": {"content": "Graph body"},
                    "from": {"emailAddress": {"name": "Recruiter", "address": "hr@example.test"}}, "isRead": False})
            if method == "POST" and url.endswith("/messages"):
                return _response(method, url, {"id": "ms-draft"})
            if method == "POST" and url.endswith("/sendMail"):
                return _response(method, url, {}, status=202)
            if method == "PATCH":
                return _response(method, url, {}, status=204)
            return _response(method, url, {})
        raise AssertionError(f"unexpected mail request {method} {url}")

    monkeypatch.setattr(mail_module.httpx, "request", fake_request)
    for provider, client_id in (("gmail", "gmail-client"), ("microsoft", "ms-client")):
        started = c.operator.post(f"/api/mail/{provider}/connect?access=full")
        assert started.status_code == 200
        query = parse_qs(urlparse(started.json()["authorization_url"]).query)
        assert query["client_id"] == [client_id]
        assert query["state"] and len(query["state"][0]) >= 40
        assert query["code_challenge_method"] == ["S256"]
        assert len(query["code_challenge"][0]) == 43
        assert "gmail.modify" in query["scope"][0] if provider == "gmail" else "Mail.ReadWrite" in query["scope"][0]
        callback = c.operator.get(f"/api/mail/oauth/{provider}/callback", params={"state": query["state"][0], "code": "auth-code"}, follow_redirects=False)
        assert callback.status_code == 303
        assert "gmail-access" not in callback.text and "ms-access" not in callback.text
        status = {row["provider"]: row for row in c.operator.get("/api/mail/status").json()}[provider]
        assert status["configured"] and status["connected"] and status["can_write"] and status["access"] == "full"
        exchange = next(call for call in calls if call[0] == "POST" and call[1].endswith("/token")
                        and ((provider == "gmail" and "googleapis" in call[1])
                             or (provider == "microsoft" and "microsoftonline" in call[1])))
        if provider == "gmail":
            assert exchange[2]["data"]["client_secret"] == "gmail-private-secret"
        else:
            assert "client_secret" not in exchange[2]["data"]

    # Cancellation consumes state, and failed token exchange and replay are rejected.
    start = c.operator.post("/api/mail/gmail/connect").json()["authorization_url"]
    state = parse_qs(urlparse(start).query)["state"][0]
    cancelled = c.operator.get("/api/mail/oauth/gmail/callback", params={"state": state, "error": "access_denied"}, follow_redirects=False)
    assert cancelled.status_code == 303 and cancelled.headers["location"].startswith("/#mail?error=")
    replay = c.operator.get("/api/mail/oauth/gmail/callback", params={"state": state, "code": "replay"}, follow_redirects=False)
    assert replay.status_code == 303 and replay.headers["location"].startswith("/#mail?error=")
    start = c.operator.post("/api/mail/gmail/connect").json()["authorization_url"]
    state = parse_qs(urlparse(start).query)["state"][0]
    monkeypatch.setattr(mail_module.httpx, "request", lambda method, url, **kw: _response(method, url, {"error": "invalid_grant"}, status=400))
    failed = c.operator.get("/api/mail/oauth/gmail/callback", params={"state": state, "code": "bad-code"}, follow_redirects=False)
    assert failed.status_code == 303 and "error=" in failed.headers["location"]
    replay = c.operator.get("/api/mail/oauth/gmail/callback", params={"state": state, "code": "replay"}, follow_redirects=False)
    assert replay.status_code == 303 and "error=" in replay.headers["location"]

    # Stored access tokens are only retrievable from Vault; mailbox responses/audit omit message bodies.
    assert c.mail.vault.get("mail:gmail:2") and "gmail-access" not in c.operator.get("/api/mail/status").text
    monkeypatch.setattr(mail_module.httpx, "request", fake_request)
    listed = c.operator.get("/api/mail/gmail/messages?folder=inbox&limit=5&q=interview&page=page1").json()
    assert listed["messages"][0]["subject"] == "Interview" and listed["next"] == "next"
    message_gets = [call for call in calls if call[0] == "GET" and "/gmail/v1/users/me/messages/m1" in call[1]]
    assert message_gets and all(dict(call[2]["params"])["format"] == "metadata" for call in message_gets)
    opened = c.operator.get("/api/mail/gmail/message?id=m1").json()
    assert opened["body_text"] == "message text" and opened["sender_email"] == "hr@example.test"
    legacy = c.operator.get("/api/mail/microsoft/inbox?limit=5").json()
    assert legacy[0]["subject"] == "Graph subject"
    graph_list = c.operator.get("/api/mail/microsoft/messages?folder=inbox&limit=5").json()
    assert graph_list["messages"][0]["id"] == "ms1"
    graph_message = c.operator.get("/api/mail/microsoft/message?id=ms1").json()
    assert graph_message["body_text"] == "Graph body" and graph_message["sender_email"] == "hr@example.test"
    assert c.operator.get('/api/mail/microsoft/messages?folder=starred&q=hello%20%22world%22').status_code == 200
    graph_search = next(call for call in reversed(calls) if call[0] == "GET" and "graph.microsoft.com" in call[1] and call[2].get("params", {}).get("$search"))
    graph_params = graph_search[2]["params"]
    assert graph_params["$search"] == r'"hello \"world\""'
    assert "$filter" not in graph_params and "$orderby" not in graph_params

    sent = c.operator.post("/api/mail/gmail/send", json={"to": "hr@example.test", "subject": "Interview", "body": "private-body", "confirm": True})
    draft = c.operator.post("/api/mail/gmail/draft", json={"to": ["hr@example.test"], "subject": "Draft", "body": "draft-body"})
    modified = c.operator.post("/api/mail/gmail/modify", json={"id": "m1", "action": "trash"})
    assert sent.status_code == 200 and sent.json()["sent"] is True
    assert draft.status_code == 200 and draft.json()["id"] == "draft-1"
    assert modified.status_code == 200 and modified.json()["done"] == 1
    assert c.operator.post("/api/mail/microsoft/send", json={"to": ["hr@example.test"], "subject": "s", "body": "b", "confirm": True}).json()["sent"]
    assert c.operator.post("/api/mail/microsoft/draft", json={"to": ["hr@example.test"], "subject": "s", "body": "b"}).status_code == 200
    assert c.operator.post("/api/mail/microsoft/modify", json={"id": "ms1", "action": "mark_read"}).status_code == 200
    audit = " ".join(row["detail"] for row in c.db.query("SELECT detail FROM audit_events"))
    assert "private-body" not in audit and "draft-body" not in audit
    assert c.operator.delete("/api/mail/gmail/connection").status_code == 200


def test_github_token_device_profile_repo_and_readme_routes(connectors, monkeypatch):
    c = connectors
    _configured(c)
    service = c.app.state.github
    from careeros import github as github_module
    calls = []
    reject_profile = [False]
    device_polls = iter([{"error": "authorization_pending"}, {"access_token": "oauth-secret-token", "scope": "user repo"}])

    def fake_request(method, url, **kwargs):
        calls.append((method, url, kwargs))
        if url == github_module.DEVICE_CODE_URL:
            return _response(method, url, {"device_code": "device-secret", "user_code": "ABCD-EFGH",
                "verification_uri": "https://github.com/login/device", "expires_in": 900, "interval": 1})
        if url == github_module.ACCESS_TOKEN_URL:
            return _response(method, url, next(device_polls))
        path = url.removeprefix(github_module.API_BASE)
        headers = {"x-oauth-scopes": "user, repo"}
        if method == "GET" and path == "/user":
            if reject_profile[0]:
                reject_profile[0] = False
                return _response(method, url, {"message": "Bad credentials"}, status=401)
            return _response(method, url, {"login": "me", "name": "Candidate", "bio": "Engineer", "html_url": "https://github.com/me",
                "public_repos": 1}, headers=headers)
        if method == "PATCH" and path == "/user":
            return _response(method, url, {"login": "me", "name": "Candidate", "bio": kwargs["json"].get("bio", "Engineer")})
        if method == "GET" and path == "/user/repos":
            assert kwargs["params"]["affiliation"] == "owner,collaborator,organization"
            if kwargs["params"]["page"] == 1:
                return _response(method, url, [{"name": f"repo{i}", "full_name": f"me/repo{i}"} for i in range(100)])
            return _response(method, url, [{"name": "project", "full_name": "me/project", "description": "old", "topics": []},
                                           {"name": "other", "full_name": "me/other"}])
        if method == "GET" and path in ("/repos/me/project/readme", "/repos/me/me/readme"):
            return _response(method, url, {"name": "README.md", "path": "README.md", "sha": "readme-sha",
                "content": base64.b64encode(b"old readme").decode(), "html_url": "https://github.com/me/project/blob/main/README.md"})
        if method == "GET" and path == "/repos/me/me":
            return _response(method, url, {"name": "me", "full_name": "me/me"})
        if method == "PUT" and "/contents/" in path:
            return _response(method, url, {"content": {"path": "README.md", "sha": "new-sha"}, "commit": {"sha": "commit-sha"}})
        if method == "PATCH" and path == "/repos/me/project":
            return _response(method, url, {"name": "project", "full_name": "me/project", "description": "updated"})
        if method == "PUT" and path == "/repos/me/project/topics":
            return _response(method, url, {"names": ["python"]})
        raise AssertionError(f"unexpected GitHub request {method} {url}")

    monkeypatch.setattr(service, "_request", fake_request)
    started = c.operator.post("/api/github/device/start", json={"private_repos": True})
    assert started.status_code == 200
    assert started.json()["user_code"] == "ABCD-EFGH" and "device-secret" not in started.text
    handle = started.json()["handle"]
    assert c.viewer.post("/api/github/device/poll", json={"handle": handle}).status_code == 403
    assert c.operator.post("/api/github/device/poll", json={"handle": handle}).json()["status"] == "pending"
    connected = c.operator.post("/api/github/device/poll", json={"handle": handle})
    assert connected.status_code == 200 and connected.json()["status"] == "connected"
    status = c.operator.get("/api/github/status").json()
    assert status["connected"] and status["login"] == "me" and status["can_write_repos"] and status["can_write_profile"]
    assert "oauth-secret-token" not in c.operator.get("/api/github/status").text
    assert c.app.state.github.vault.get("github:3") is None  # viewer cannot see another user's credential
    assert c.app.state.github.vault.get("github:2") and "oauth-secret-token" in c.app.state.github.vault.get("github:2")

    token_result = c.operator.post("/api/github/token", json={"token": "pat-secret-token"})
    assert token_result.status_code == 200 and "pat-secret-token" not in token_result.text
    assert c.operator.get("/api/github/profile").json()["login"] == "me"
    repos = c.operator.get("/api/github/repos?limit=10").json()
    assert len(repos) == 10 and repos[0]["full_name"] == "me/repo0"
    assert c.operator.get("/api/github/readme?repo=me%2Fproject").json()["readme"]["content"] == "old readme"
    assert c.operator.get("/api/github/profile-readme").json()["exists"] is True
    profile = c.operator.patch("/api/github/profile", json={"bio": "Updated bio", "confirm": True})
    assert profile.status_code == 200 and profile.json()["bio"] == "Updated bio"
    repo_update = c.operator.patch("/api/github/repos", json={"repo": "me/project", "description": "updated", "topics": ["Python"], "confirm": True})
    assert repo_update.status_code == 200 and repo_update.json()["topics"] == ["python"]
    readme = c.operator.put("/api/github/readme", json={"repo": "me/project", "content": "new README", "confirm": True})
    assert readme.status_code == 200 and readme.json()["commit_sha"] == "commit-sha"
    profile_readme = c.operator.put("/api/github/readme", json={"profile": True, "content": "profile README", "confirm": True})
    assert profile_readme.status_code == 200
    assert any("/contents/README.md" in call[1] and call[0] == "PUT" for call in calls)
    assert c.operator.delete("/api/github/connection").status_code == 200


def test_linkedin_oauth_cancel_failure_replay_and_post(connectors, monkeypatch):
    c = connectors
    _configured(c)
    service = c.app.state.linkedin
    calls = []

    def fake_request(method, url, **kwargs):
        calls.append((method, url, kwargs))
        if url.endswith("/accessToken"):
            if kwargs.get("data", {}).get("code") == "bad-code":
                return 400, {}, {"error": "invalid_grant"}
            return 200, {}, {"access_token": "li-access-token", "refresh_token": "li-refresh-secret", "expires_in": 3600,
                "scope": "openid profile email w_member_social"}
        if url.endswith("/userinfo"):
            return 200, {}, {"sub": "person-1", "name": "Candidate", "email": "candidate@example.test"}
        if url.endswith("/posts"):
            assert kwargs["json"]["commentary"] == r"Great \#career"
            return 201, {"x-restli-id": "urn:li:share:post-1"}, {}
        raise AssertionError(f"unexpected LinkedIn request {method} {url}")

    monkeypatch.setattr(service, "_request", fake_request)
    cancelled_url = c.operator.post("/api/linkedin/connect").json()["authorization_url"]
    cancel_state = parse_qs(urlparse(cancelled_url).query)["state"][0]
    params = parse_qs(urlparse(cancelled_url).query)
    assert params["scope"] == ["openid profile email w_member_social"] and "code_challenge" not in params
    cancelled = c.operator.get("/api/linkedin/oauth/callback", params={"error": "access_denied", "state": cancel_state}, follow_redirects=False)
    assert cancelled.status_code == 303 and cancelled.headers["location"].startswith("/#linkedin?error=")
    replay = c.operator.get("/api/linkedin/oauth/callback", params={"state": cancel_state, "code": "replay"}, follow_redirects=False)
    assert replay.status_code == 303 and replay.headers["location"].startswith("/#linkedin?error=")

    bad_url = c.operator.post("/api/linkedin/connect").json()["authorization_url"]
    bad_state = parse_qs(urlparse(bad_url).query)["state"][0]
    failed = c.operator.get("/api/linkedin/oauth/callback", params={"state": bad_state, "code": "bad-code"}, follow_redirects=False)
    assert failed.status_code == 303 and "error=" in failed.headers["location"]
    replay = c.operator.get("/api/linkedin/oauth/callback", params={"state": bad_state, "code": "replay"}, follow_redirects=False)
    assert replay.status_code == 303 and "error=" in replay.headers["location"]

    desc_url = c.operator.post("/api/linkedin/connect").json()["authorization_url"]
    desc_state = parse_qs(urlparse(desc_url).query)["state"][0]
    provider_error = c.operator.get("/api/linkedin/oauth/callback", params={"state": desc_state,
        "error": "access_denied", "error_description": "Member declined access"}, follow_redirects=False)
    assert provider_error.status_code == 303 and "Member%20declined%20access" in provider_error.headers["location"]
    auth_url = c.operator.post("/api/linkedin/connect").json()["authorization_url"]
    state = parse_qs(urlparse(auth_url).query)["state"][0]
    callback = c.operator.get("/api/linkedin/oauth/callback", params={"state": state, "code": "good-code"}, follow_redirects=False)
    assert callback.status_code == 303 and callback.headers["location"] == "/#linkedin"
    assert "li-access-token" not in callback.text and "li-refresh-secret" not in callback.text
    status = c.operator.get("/api/linkedin/status").json()
    assert status["configured"] and status["connected"] and status["can_post"] and status["name"] == "Candidate"
    assert status["expires_at"]
    assert "li-access-token" not in c.operator.get("/api/linkedin/status").text
    assert c.app.state.linkedin.vault.get("linkedin:2") and "li-access-token" in c.app.state.linkedin.vault.get("linkedin:2")
    assert c.operator.post("/api/linkedin/refresh").status_code == 200
    posted = c.operator.post("/api/linkedin/post", json={"text": "Great #career", "confirm": True})
    assert posted.status_code == 200 and posted.json()["id"] == "urn:li:share:post-1"
    assert "Great #career" not in " ".join(row["detail"] for row in c.db.query("SELECT detail FROM audit_events"))
    assert c.operator.delete("/api/linkedin/connection").status_code == 200


def test_connector_ai_routes_and_frontend_paths_registered(connectors, monkeypatch):
    c = connectors
    _configured(c)
    from careeros import assist
    # The AI service is orthogonal to the connectors; stub it to exercise the real HTTP route/dependency layer.
    for name in ("mail_compose", "mail_reply", "mail_triage", "github_optimize", "linkedin_optimize", "linkedin_post"):
        monkeypatch.setattr(assist, name, lambda *args, **kwargs: {"ok": True, "model": "fake"})
    assert c.operator.post("/api/mail/ai/compose", json={"instruction": "compose", "to": "a@example.test"}).status_code == 200
    # This route needs an actual message lookup, so give the connector a fake successful summary.
    monkeypatch.setattr(c.mail, "message", lambda *a, **k: {"id": "m1", "sender": "a@example.test", "subject": "s"})
    assert c.operator.post("/api/mail/gmail/ai/reply", json={"id": "m1"}).status_code == 200
    monkeypatch.setattr(c.mail, "messages", lambda *a, **k: {"messages": [{"id": "m1"}], "next": None})
    assert c.operator.post("/api/mail/gmail/ai/triage", json={}).status_code == 200
    gh = c.app.state.github
    monkeypatch.setattr(gh, "profile", lambda *a: {"login": "me"})
    monkeypatch.setattr(gh, "repos", lambda *a: [])
    monkeypatch.setattr(gh, "profile_readme", lambda *a: {"exists": False, "readme": None})
    assert c.operator.post("/api/github/ai/optimize", json={}).status_code == 200
    assert c.operator.post("/api/linkedin/ai/optimize", json={}).status_code == 200
    assert c.operator.post("/api/linkedin/ai/post", json={}).status_code == 200

    # Inventory all connector API URL strings in the relevant browser bundles and require a route match.
    sources = ["src/careeros/static/pages.js", *[str(p) for p in __import__("pathlib").Path("src/careeros/static").glob("page_*.js")]]
    literals = []
    for source in sources:
        text = __import__("pathlib").Path(source).read_text(encoding="utf-8-sig")
        literals.extend(re.findall(r"[`\"'](/api/(?:mail|github|linkedin)[^`\"']*)[`\"']", text))
    assert literals, "no connector URLs discovered in browser bundles"
    routes = [route for route in c.app.routes if getattr(route, "path", "").startswith("/api/")]
    for literal in literals:
        path = re.sub(r"\$\{[^}]+\}", "gmail", literal).split("?", 1)[0]
        assert any(route.path_regex.fullmatch(path) for route in routes), f"unregistered frontend connector URL: {literal}"

