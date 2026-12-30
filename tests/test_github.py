import base64
import json

import httpx
import pytest

from careeros.db import Database
from careeros.github import (
    GitHubAuthError,
    GitHubError,
    GitHubPermissionError,
    GitHubService,
    GitHubValidationError,
)
from careeros.security import Vault

TOKEN = "ghp_secrettoken123"


@pytest.fixture
def gh(tmp_path):
    db = Database(tmp_path / "gh.db")
    vault = Vault(db, tmp_path / "secret.key")
    return GitHubService(vault, "client-id"), vault


@pytest.fixture
def calls(monkeypatch):
    class Log(list):
        routes: dict

    log = Log()
    routes = {}

    def fake(method, url, **kwargs):
        log.append((method, url, kwargs))
        handler = routes.get((method, url))
        if handler is None:
            raise AssertionError(f"unexpected {method} {url}")
        result = handler(kwargs) if callable(handler) else handler
        if isinstance(result, httpx.Response):
            return result
        status, body, headers = result
        return httpx.Response(status, json=body, headers=headers, request=httpx.Request(method, url))

    monkeypatch.setattr(httpx, "request", fake)
    log.routes = routes
    return log


def connect(gh, calls):
    service, _ = gh
    calls.routes[("GET", "https://api.github.com/user")] = (200, {"login": "octo"}, {"x-oauth-scopes": "user, public_repo"})
    return service.connect_token(1, TOKEN, "tester")


def test_pat_connect_stores_token_in_vault_only(gh, calls):
    service, vault = gh
    status = connect(gh, calls)
    assert TOKEN not in json.dumps(status)
    assert status["connected"] and status["login"] == "octo" and status["kind"] == "pat"
    assert status["scopes"] == ["user", "public_repo"]
    assert status["can_write_profile"] and status["can_write_repos"]
    assert json.loads(vault.get("github:1"))["token"] == TOKEN
    assert calls[0][2]["headers"]["Authorization"] == f"Bearer {TOKEN}"
    assert service.status(2)["connected"] is False
    for bad in ("", "a b", "x" * 256):
        with pytest.raises(GitHubAuthError):
            service.connect_token(1, bad, "tester")


def test_bad_token_is_auth_error(gh, calls):
    service, vault = gh
    calls.routes[("GET", "https://api.github.com/user")] = (401, {"message": "Bad credentials"}, {})
    with pytest.raises(GitHubAuthError, match="reconnect"):
        service.connect_token(1, TOKEN, "tester")
    assert vault.get("github:1") is None


def test_device_flow_pending_then_connected_and_user_bound(gh, calls):
    service, vault = gh
    calls.routes[("POST", "https://github.com/login/device/code")] = (
        200, {"device_code": "dev123", "user_code": "ABCD-1234", "verification_uri": "https://github.com/login/device",
              "expires_in": 900, "interval": 5}, {})
    started = service.device_start(1, "tester")
    assert "device_code" not in started and started["user_code"] == "ABCD-1234"
    token_url = "https://github.com/login/oauth/access_token"
    calls.routes[("POST", token_url)] = (200, {"error": "authorization_pending"}, {})
    assert service.device_poll(1, started["handle"])["status"] == "pending"
    with pytest.raises(GitHubAuthError):
        service.device_poll(2, started["handle"])
    calls.routes[("POST", token_url)] = (200, {"access_token": "gho_abc", "scope": "user,public_repo"}, {})
    calls.routes[("GET", "https://api.github.com/user")] = (200, {"login": "octo"}, {})
    assert service.device_poll(1, started["handle"])["status"] == "connected"
    assert json.loads(vault.get("github:1"))["kind"] == "oauth"
    assert json.loads(vault.get("github:1"))["scopes"] == ["user", "public_repo"]
    poll = [c for c in calls if c[1] == token_url][-1][2]["data"]
    assert poll["grant_type"] == "urn:ietf:params:oauth:grant-type:device_code" and "client_secret" not in poll
    with pytest.raises(GitHubAuthError):
        service.device_poll(1, started["handle"])
    service.client_id = ""
    from careeros.github import GitHubNotConfigured
    with pytest.raises(GitHubNotConfigured):
        service.device_start(1, "tester")


def test_update_profile_whitelists_and_validates(gh, calls):
    service, _ = gh
    connect(gh, calls)
    calls.routes[("PATCH", "https://api.github.com/user")] = (200, {"login": "octo", "bio": "hi"}, {})
    result = service.update_profile(1, {"bio": "hi", "hireable": True, "login": "evil", "email": "x@y.z"})
    assert result["bio"] == "hi"
    assert calls[-1][2]["json"] == {"bio": "hi", "hireable": True}
    before = len(calls)
    with pytest.raises(GitHubValidationError):
        service.update_profile(1, {"bio": "x" * 161})
    with pytest.raises(GitHubValidationError):
        service.update_profile(1, {"name": "a\r\nb"})
    assert len(calls) == before


def test_put_file_validates_then_sends_base64_and_sha(gh, calls):
    service, _ = gh
    connect(gh, calls)
    before = len(calls)
    for path in ("../x", "/abs", "a\\b", "a//b"):
        with pytest.raises(GitHubValidationError):
            service.put_file(1, "octo", "octo", path, "x", "msg")
    with pytest.raises(GitHubValidationError):
        service.put_file(1, "oc/to", "octo", "README.md", "x", "msg")
    assert len(calls) == before
    url = "https://api.github.com/repos/octo/octo/contents/docs/my%20file.md"
    calls.routes[("PUT", url)] = (200, {"content": {"sha": "s2", "html_url": "u"}, "commit": {"sha": "c1"}}, {})
    result = service.put_file(1, "octo", "octo", "docs/my file.md", "héllo", "update", sha="s1", branch="main")
    assert result == {"commit_sha": "c1", "html_url": "u", "sha": "s2"}
    body = calls[-1][2]["json"]
    assert base64.b64decode(body["content"]).decode() == "héllo"
    assert body["sha"] == "s1" and body["branch"] == "main"


def test_set_topics_normalises_and_validates(gh, calls):
    service, _ = gh
    connect(gh, calls)
    url = "https://api.github.com/repos/octo/repo/topics"
    calls.routes[("PUT", url)] = lambda kw: (200, {"names": kw["json"]["names"]}, {})
    assert service.set_topics(1, "octo", "repo", ["Python", "python", " ai-tools "]) == ["python", "ai-tools"]
    for bad in (["-bad"], ["has space"], ["a" * 51], [f"t{i}" for i in range(21)]):
        with pytest.raises(GitHubValidationError):
            service.set_topics(1, "octo", "repo", bad)


def test_rate_limit_vs_permission_403(gh, calls):
    service, _ = gh
    connect(gh, calls)
    url = "https://api.github.com/user"
    calls.routes[("PATCH", url)] = (403, {"message": "limit"}, {"x-ratelimit-remaining": "0", "x-ratelimit-reset": "1893456000"})
    with pytest.raises(GitHubError, match="rate limit") as limited:
        service.update_profile(1, {"bio": "x"})
    assert not isinstance(limited.value, GitHubPermissionError)
    calls.routes[("PATCH", url)] = (403, {"message": "forbidden"}, {"x-ratelimit-remaining": "42"})
    with pytest.raises(GitHubPermissionError, match="user"):
        service.update_profile(1, {"bio": "x"})
