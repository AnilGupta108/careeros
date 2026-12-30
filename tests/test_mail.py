import base64
import json
import logging
import time
from urllib.parse import parse_qs, urlparse

from email.parser import BytesParser
from email import policy

import httpx
import pytest
from fastapi.testclient import TestClient

from careeros.__main__ import OAuthAccessLogFilter
from careeros.api.app import create_app
from careeros.config import Config
from careeros.db import Database
from careeros.mail import (
    GOOGLE_SCOPE,
    GOOGLE_FULL_SCOPE,
    MICROSOFT_SCOPE,
    MICROSOFT_FULL_SCOPES,
    MailAuthorizationError,
    MailError,
    MailPermissionError,
    MailService,
)
from careeros.security import Vault


@pytest.fixture
def mail_service(tmp_path):
    db = Database(tmp_path / "mail.db")
    vault = Vault(db, tmp_path / "secret.key")
    return MailService(vault, "google-client", "microsoft-client", "http://127.0.0.1:8765"), vault


def store_token(vault, provider, scope, expires_at=None, access=None):
    token = {
        "access_token": "old-access",
        "refresh_token": "refresh",
        "scope": scope,
        "expires_at": expires_at if expires_at is not None else time.time() + 3600,
    }
    if access is not None:
        token["access"] = access
    vault.put(f"mail:{provider}:1", provider, json.dumps(token), "test")


def response(url, data):
    return httpx.Response(200, json=data, request=httpx.Request("GET", url))


def test_oauth_pkce_state_is_one_time_and_tokens_stay_in_vault(mail_service, monkeypatch):
    service, vault = mail_service
    authorization_url = service.begin_authorization("gmail", 1, "operator", access="metadata")
    query = parse_qs(urlparse(authorization_url).query)
    assert query["code_challenge_method"] == ["S256"]
    assert len(query["code_challenge"][0]) == 43
    assert query["redirect_uri"] == ["http://127.0.0.1:8765/api/mail/oauth/gmail/callback"]
    calls = []

    def fake_request(method, url, **kwargs):
        calls.append((method, url, kwargs))
        return response(url, {
            "access_token": "access-token",
            "refresh_token": "refresh-token",
            "expires_in": 3600,
            "scope": GOOGLE_SCOPE,
        })

    monkeypatch.setattr("careeros.mail.httpx.request", fake_request)
    service.complete_authorization("gmail", query["state"][0], "authorization-code")
    stored = json.loads(vault.get("mail:gmail:1"))
    assert stored["access_token"] == "access-token"
    assert calls[0][2]["data"]["code_verifier"]
    with pytest.raises(MailAuthorizationError, match="invalid, expired, or already used"):
        service.complete_authorization("gmail", query["state"][0], "authorization-code")


def test_oauth_rejects_missing_or_broader_scopes_and_accepts_graph_scope(mail_service):
    service, _ = mail_service
    with pytest.raises(MailAuthorizationError, match="metadata-only"):
        service._validated_token("gmail", {"access_token": "x", "expires_in": 10, "scope": "gmail.readonly"})
    with pytest.raises(MailAuthorizationError, match="broader"):
        service._validated_token("microsoft", {
            "access_token": "x", "expires_in": 10, "scope": "Mail.ReadBasic Mail.Read",
        })
    token = service._validated_token("microsoft", {
        "access_token": "x", "expires_in": 10, "scope": "Mail.ReadBasic offline_access",
    })
    assert token["scope"] == "Mail.ReadBasic offline_access"
    assert MICROSOFT_SCOPE.casefold().endswith("mail.readbasic")


def test_gmail_inbox_returns_only_metadata(mail_service, monkeypatch):
    service, vault = mail_service
    store_token(vault, "gmail", GOOGLE_SCOPE)
    responses = [
        {"messages": [{"id": "message/one"}]},
        {"payload": {"headers": [
            {"name": "From", "value": "Hiring Team <jobs@example.com>"},
            {"name": "Subject", "value": "<script>Interview</script>"},
            {"name": "Date", "value": "Mon, 01 Jan 2026 10:00:00 +0000"},
        ]}, "labelIds": ["INBOX", "UNREAD"], "snippet": "must not be returned",
         "body": {"data": "must not be returned"}},
    ]
    monkeypatch.setattr("careeros.mail.httpx.request", lambda method, url, **kwargs: response(url, responses.pop(0)))
    messages = service.inbox("gmail", 1, 1)
    assert messages == [{
        "provider": "gmail",
        "id": "message/one",
        "sender": "Hiring Team <jobs@example.com>",
        "sender_email": "jobs@example.com",
        "subject": "<script>Interview</script>",
        "received_at": "Mon, 01 Jan 2026 10:00:00 +0000",
        "is_read": False,
    }]
    assert "body" not in messages[0] and "snippet" not in messages[0]


def test_microsoft_refresh_retains_previously_granted_scope(mail_service, monkeypatch):
    service, vault = mail_service
    store_token(vault, "microsoft", "Mail.ReadBasic offline_access", expires_at=0)
    requests = []

    def fake_request(method, url, **kwargs):
        requests.append((method, url, kwargs))
        if method == "POST":
            return response(url, {"access_token": "new-access", "expires_in": 3600})
        return response(url, {"value": [{
            "id": "m1",
            "subject": "Recruiter reply",
            "from": {"emailAddress": {"name": "Recruiter", "address": "hr@example.com"}},
            "receivedDateTime": "2026-01-01T10:00:00Z",
            "isRead": False,
            "body": {"content": "not returned"},
        }]})

    monkeypatch.setattr("careeros.mail.httpx.request", fake_request)
    messages = service.inbox("microsoft", 1)
    assert messages[0]["sender"] == "Recruiter"
    assert "body" not in messages[0]
    assert requests[0][2]["data"]["grant_type"] == "refresh_token"
    stored = json.loads(vault.get("mail:microsoft:1"))
    assert stored["scope"] == "Mail.ReadBasic offline_access"
    assert stored["refresh_token"] == "refresh"


def test_malformed_stored_token_and_provider_error_are_reported(mail_service, monkeypatch):
    service, vault = mail_service
    vault.put("mail:gmail:1", "gmail", json.dumps({
        "access_token": "x", "refresh_token": "r", "scope": GOOGLE_SCOPE, "expires_at": "not-a-number",
    }), "test")
    with pytest.raises(MailError, match="stored provider authorization is invalid"):
        service.inbox("gmail", 1)

    store_token(vault, "gmail", GOOGLE_SCOPE, expires_at=0)

    def fail_request(method, url, **kwargs):
        request = httpx.Request(method, url)
        raise httpx.HTTPStatusError("provider failure", request=request, response=httpx.Response(429, request=request))

    monkeypatch.setattr("careeros.mail.httpx.request", fail_request)
    with pytest.raises(MailError, match="rate limit"):
        service.inbox("gmail", 1)


def test_mail_routes_require_session_and_csrf(tmp_path):
    config = Config(home=tmp_path, host="127.0.0.1", port=0)
    with TestClient(create_app(config, start_worker=False), base_url="http://testserver") as client:
        assert client.get("/api/mail/status").status_code == 401
        client.post("/api/setup", json={"username": "admin", "password": "correct horse battery"})
        login = client.post("/api/login", json={"username": "admin", "password": "correct horse battery"})
        client.headers["X-CSRF-Token"] = login.json()["csrf"]
        status = client.get("/api/mail/status")
        assert status.status_code == 200
        assert [row["provider"] for row in status.json()] == ["gmail", "microsoft", "imap"]
        assert client.post("/api/mail/gmail/connect").status_code == 503
        client.headers.pop("X-CSRF-Token")
        assert client.post("/api/mail/gmail/connect").status_code == 403


def test_oauth_access_log_filter_redacts_callback_query():
    record = logging.LogRecord(
        "uvicorn.access", logging.INFO, "", 1, "", args=(
            "127.0.0.1", "GET",
            "/api/mail/oauth/gmail/callback?code=secret-code&state=secret-state",
            "1.1", 303,
        ), exc_info=None,
    )
    assert OAuthAccessLogFilter().filter(record)
    assert record.args[2] == "/api/mail/oauth/gmail/callback"
    assert "secret-code" not in repr(record.args)


def test_full_oauth_scope_is_persisted(mail_service, monkeypatch):
    service, vault = mail_service
    url = service.begin_authorization("gmail", 1, "operator")
    query = parse_qs(urlparse(url).query)
    assert query["scope"] == [GOOGLE_FULL_SCOPE]
    monkeypatch.setattr("careeros.mail.httpx.request", lambda method, url, **kwargs: response(url, {
        "access_token": "full-access", "refresh_token": "refresh", "expires_in": 3600,
        "scope": GOOGLE_FULL_SCOPE,
    }))
    service.complete_authorization("gmail", query["state"][0], "code")
    stored = json.loads(vault.get("mail:gmail:1"))
    assert stored["access"] == "full"
    assert service.status(1)[0]["can_write"] is True
    token = service._validated_token("microsoft", {
        "access_token": "x", "expires_in": 10, "scope": MICROSOFT_FULL_SCOPES,
    }, "full")
    assert token["access"] == "full"


def test_metadata_mailbox_cannot_send(mail_service, monkeypatch):
    service, vault = mail_service
    store_token(vault, "gmail", GOOGLE_SCOPE)
    calls = []
    monkeypatch.setattr("careeros.mail.httpx.request", lambda *args, **kwargs: calls.append(args))
    with pytest.raises(MailPermissionError) as error:
        service.send("gmail", 1, ["person@example.com"], "Hello", "Body")
    assert error.value.status_code == 403
    assert "reconnect" in str(error.value)
    assert calls == []


def test_gmail_send_builds_reply_mime(mail_service, monkeypatch):
    service, vault = mail_service
    store_token(vault, "gmail", GOOGLE_FULL_SCOPE, access="full")
    calls = []

    def fake_request(method, url, **kwargs):
        calls.append((method, url, kwargs))
        if method == "GET":
            return response(url, {"threadId": "thread/1", "payload": {"headers": [
                {"name": "Message-ID", "value": "<original@example.com>"},
                {"name": "References", "value": "<older@example.com>"},
                {"name": "Subject", "value": "Interview"},
            ]}})
        return response(url, {"id": "sent-id"})

    monkeypatch.setattr("careeros.mail.httpx.request", fake_request)
    result = service.send("gmail", 1, ["person@example.com"], "Interview", "Thanks", reply_to_id="id/1")
    assert result == {"id": "sent-id", "sent": True}
    assert calls[0][1].endswith("id%2F1")
    payload = calls[1][2]["json"]
    raw = payload["raw"]
    mime = BytesParser(policy=policy.default).parsebytes(base64.urlsafe_b64decode(raw + "=" * (-len(raw) % 4)))
    assert mime["To"] == "person@example.com"
    assert mime["Subject"] == "Re: Interview"
    assert mime["In-Reply-To"] == "<original@example.com>"
    assert mime["References"] == "<older@example.com> <original@example.com>"
    assert payload["threadId"] == "thread/1"


def test_send_rejects_bad_address_before_http(mail_service, monkeypatch):
    service, vault = mail_service
    store_token(vault, "gmail", GOOGLE_FULL_SCOPE, access="full")
    calls = []
    monkeypatch.setattr("careeros.mail.httpx.request", lambda *args, **kwargs: calls.append(args))
    with pytest.raises(MailAuthorizationError, match="valid email"):
        service.send("gmail", 1, ["person@example.com\r\nBcc:evil@example.com"], "Hello", "Body")
    assert calls == []


def test_microsoft_sendmail_accepts_empty_202(mail_service, monkeypatch):
    service, vault = mail_service
    store_token(vault, "microsoft", MICROSOFT_FULL_SCOPES, access="full")
    calls = []

    def fake_request(method, url, **kwargs):
        calls.append((method, url, kwargs))
        return httpx.Response(202, request=httpx.Request(method, url))

    monkeypatch.setattr("careeros.mail.httpx.request", fake_request)
    assert service.send("microsoft", 1, ["person@example.com"], "Hello", "Body") == {"id": None, "sent": True}
    assert calls[0][1].endswith("/me/sendMail")
    assert calls[0][2]["json"]["saveToSentItems"] is True


@pytest.mark.parametrize("mime_type,content,expected", [
    ("text/plain", "Plain body", "Plain body"),
    ("text/html", "<p>Hello <b>there</b></p><script>bad()</script>", "Hello there"),
])
def test_gmail_message_extracts_plain_body(mail_service, monkeypatch, mime_type, content, expected):
    service, vault = mail_service
    store_token(vault, "gmail", GOOGLE_FULL_SCOPE, access="full")
    encoded = base64.urlsafe_b64encode(content.encode()).decode().rstrip("=")
    payload = {"mimeType": mime_type, "body": {"data": encoded}}
    monkeypatch.setattr("careeros.mail.httpx.request", lambda method, url, **kwargs: response(url, {
        "id": "m1", "threadId": "t1", "payload": payload, "labelIds": ["INBOX"],
    }))
    message = service.message("gmail", 1, "m1")
    assert message["body_text"] == expected


def test_modify_archive_and_trash_mapping(mail_service, monkeypatch):
    service, vault = mail_service
    store_token(vault, "gmail", GOOGLE_FULL_SCOPE, access="full")
    store_token(vault, "microsoft", MICROSOFT_FULL_SCOPES, access="full")
    calls = []
    monkeypatch.setattr("careeros.mail.httpx.request", lambda method, url, **kwargs: (
        calls.append((method, url, kwargs)) or response(url, {})
    ))
    for provider in ("gmail", "microsoft"):
        for action in ("archive", "trash"):
            assert service.modify(provider, 1, "a/b", action) == {"ok": True}
    gmail_archive, gmail_trash, graph_archive, graph_trash = calls
    assert gmail_archive[1].endswith("a%2Fb/modify")
    assert gmail_archive[2]["json"]["removeLabelIds"] == ["INBOX"]
    assert gmail_trash[1].endswith("a%2Fb/trash")
    assert graph_archive[2]["json"] == {"destinationId": "archive"}
    assert graph_trash[2]["json"] == {"destinationId": "deleteditems"}
