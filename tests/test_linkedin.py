import json
import time
from urllib.parse import parse_qs, urlparse

import httpx
import pytest

from careeros import linkedin
from careeros.db import Database
from careeros.linkedin import (
    LinkedInAuthError,
    LinkedInPermissionError,
    LinkedInService,
)
from careeros.security import Vault


@pytest.fixture
def env(tmp_path):
    db = Database(tmp_path / "li.db")
    vault = Vault(db, tmp_path / "secret.key")
    return LinkedInService(vault, "client-id"), vault


def resp(status, data=None, headers=None):
    return httpx.Response(status, json=data, headers=headers, request=httpx.Request("GET", "https://x"))


def store(vault, scope="openid profile email w_member_social", expires_at=None):
    token = {
        "access_token": "tok-secret",
        "scope": scope,
        "sub": "abc123",
        "name": "Ada",
        "expires_at": expires_at if expires_at is not None else time.time() + 3600,
    }
    vault.put("linkedin:1", "linkedin", json.dumps(token), "test")


def no_network(monkeypatch):
    def fail(*a, **k):
        raise AssertionError("network must not be used")

    monkeypatch.setattr(httpx, "request", fail)


def test_not_configured_without_secret(env):
    service, vault = env
    assert service.status(1)["configured"] is False
    with pytest.raises(linkedin.LinkedInNotConfigured):
        service.begin_authorization(1, "op")
    vault.put("linkedin:client_secret", "linkedin", "s3cret", "op")
    assert service.status(1)["configured"] is True


def test_authorization_flow_stores_token_only_in_vault(env, monkeypatch):
    service, vault = env
    vault.put("linkedin:client_secret", "linkedin", "s3cret", "op")
    url = service.begin_authorization(1, "op")
    query = parse_qs(urlparse(url).query)
    assert query["scope"] == ["openid profile email w_member_social"]
    assert query["redirect_uri"] == ["http://127.0.0.1:8765/api/linkedin/oauth/callback"]
    assert "code_challenge" not in query
    state = query["state"][0]
    calls = []

    def fake(method, url, **kwargs):
        calls.append((method, url, kwargs))
        if url == linkedin.TOKEN_URL:
            return resp(200, {"access_token": "tok-secret", "expires_in": 5184000, "scope": "openid,profile,email,w_member_social"})
        return resp(200, {"sub": "abc123", "name": "Ada L", "email": "a@x.io", "picture": "https://p"})

    monkeypatch.setattr(httpx, "request", fake)
    service.complete_authorization(state, "the-code")
    form = calls[0][2]["data"]
    assert form["client_secret"] == "s3cret" and form["code"] == "the-code" and form["grant_type"] == "authorization_code"
    status = service.status(1)
    assert status["connected"] and status["can_post"] and not status["expired"]
    assert status["name"] == "Ada L" and "tok-secret" not in json.dumps(status)
    assert json.loads(vault.get("linkedin:1"))["sub"] == "abc123"
    with pytest.raises(LinkedInAuthError):
        service.complete_authorization(state, "the-code")


def test_create_post_request_and_escaping(env, monkeypatch):
    service, vault = env
    store(vault)
    seen = {}

    def fake(method, url, **kwargs):
        seen.update(method=method, url=url, **kwargs)
        return resp(201, None, {"x-restli-id": "urn:li:share:99"})

    monkeypatch.setattr(httpx, "request", fake)
    result = service.create_post(1, "  Hi #job *now* (a_b)  ", "CONNECTIONS")
    assert result == {"id": "urn:li:share:99", "url": "https://www.linkedin.com/feed/update/urn:li:share:99/"}
    assert seen["url"] == "https://api.linkedin.com/rest/posts"
    assert seen["headers"]["LinkedIn-Version"] == linkedin.LINKEDIN_VERSION
    assert seen["headers"]["X-Restli-Protocol-Version"] == "2.0.0"
    assert seen["headers"]["Authorization"] == "Bearer tok-secret"
    body = seen["json"]
    assert body["author"] == "urn:li:person:abc123" and body["visibility"] == "CONNECTIONS"
    assert body["commentary"] == r"Hi \#job \*now\* \(a\_b\)"


def test_post_requires_scope_and_valid_token(env, monkeypatch):
    service, vault = env
    no_network(monkeypatch)
    store(vault, scope="openid profile email")
    with pytest.raises(LinkedInPermissionError) as exc:
        service.create_post(1, "hello")
    assert exc.value.status_code == 403
    store(vault, expires_at=time.time() - 5)
    assert service.status(1)["expired"] is True
    with pytest.raises(LinkedInAuthError, match="reconnect"):
        service.create_post(1, "hello")


def test_post_error_mapping(env, monkeypatch):
    service, vault = env
    store(vault)
    monkeypatch.setattr(httpx, "request", lambda *a, **k: resp(422, {"message": "x" * 500}))
    with pytest.raises(linkedin.LinkedInError) as exc:
        service.create_post(1, "hello")
    assert len(str(exc.value)) < 400
    monkeypatch.setattr(httpx, "request", lambda *a, **k: resp(429, {}))
    with pytest.raises(linkedin.LinkedInError, match="rate limit"):
        service.create_post(1, "hello")
