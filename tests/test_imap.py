import imaplib
import json
import re
import smtplib
from email.message import EmailMessage

import pytest
from fastapi.testclient import TestClient

from careeros import imapmail
from careeros.api.app import create_app
from careeros.config import Config
from careeros.db import Database
from careeros.mail import MailAuthorizationError, MailError, MailNotConnected, MailService
from careeros.security import Vault

PASSWORD = "abcdefghijklmnop"
HOSTS = {"imap.gmail.com": ["142.250.1.1"], "smtp.gmail.com": ["142.250.1.2"],
         "mail.example.org": ["93.184.216.34"], "outlook.office365.com": ["52.96.0.1"],
         "smtp.office365.com": ["52.96.0.2"], "sneaky.example.net": ["10.1.2.3"]}


def raw_message(subject="Interview", sender="Jane Doe <jane@example.com>", body="Hello there", html=False):
    msg = EmailMessage()
    msg["From"], msg["To"], msg["Subject"] = sender, "me@gmail.com", subject
    msg["Date"], msg["Message-ID"] = "Mon, 1 Jan 2026 10:00:00 +0000", "<abc@example.com>"
    if html:
        msg.set_content("x")
        msg.add_alternative(f"<p>{body}</p><script>alert(1)</script>", subtype="html")
    else:
        msg.set_content(body)
    return msg.as_bytes()


class FakeImap:
    instances = []
    fail_login = False

    def __init__(self):
        self.capabilities = ("IMAP4REV1", "UIDPLUS")
        self.calls, self.logged_out, self.selected, self.appended = [], False, None, []
        self.mail = {"INBOX": {5: (raw_message(), "\\Seen"), 6: (raw_message("Offer", body="Congrats"), "")},
                     "[Gmail]/All Mail": {5: (raw_message(), "")}}
        FakeImap.instances.append(self)

    def login(self, user, password):
        if FakeImap.fail_login:
            raise imaplib.IMAP4.error("AUTHENTICATIONFAILED")
        self.calls.append(("login", user))

    def logout(self):
        self.logged_out = True

    def list(self):
        return "OK", [b'(\\HasNoChildren) "/" "INBOX"', b'(\\HasNoChildren \\Sent) "/" "[Gmail]/Sent Mail"',
                      b'(\\HasNoChildren \\Drafts) "/" "[Gmail]/Drafts"', b'(\\HasNoChildren \\Trash) "/" "[Gmail]/Trash"',
                      b'(\\HasNoChildren \\All) "/" "[Gmail]/All Mail"', b'(\\Noselect \\HasChildren) "/" "[Gmail]"']

    def select(self, name, readonly=False):
        self.selected = name.strip('"')
        self.calls.append(("select", self.selected, readonly))
        return "OK", [b"2"]

    def response(self, name):
        return name, [b"77"]

    def uid(self, command, *args):
        self.calls.append((command, *args))
        folder = self.mail.setdefault(self.selected, {})
        if command == "SEARCH":
            return "OK", [" ".join(str(u) for u in folder).encode()]
        if command == "FETCH":
            uids = [int(u) for u in args[0].split(",")]
            if "RFC822.SIZE" in args[1]:
                return "OK", [f"{uids[0]} (UID {uids[0]} RFC822.SIZE 500)".encode()]
            out = []
            for uid in uids:
                raw, flags = folder[uid]
                out += [(f"{uid} (UID {uid} FLAGS ({flags}) BODY[] {{{len(raw)}}}".encode(), raw), b")"]
            return "OK", out
        return "OK", [b""]

    def append(self, folder, flags, date, data):
        self.appended.append((folder, flags, data))
        return "OK", [b"[APPENDUID 77 9] Append completed"]

    def expunge(self):
        self.calls.append(("expunge",))
        return "OK", [b""]


class FakeSmtp:
    instances = []

    def __init__(self):
        self.sent, self.quit_called = [], False
        FakeSmtp.instances.append(self)

    def login(self, user, password):
        self.user = user

    def send_message(self, msg):
        self.sent.append(msg)

    def quit(self):
        self.quit_called = True


@pytest.fixture(autouse=True)
def fakes(monkeypatch):
    FakeImap.instances, FakeSmtp.instances, FakeImap.fail_login = [], [], False
    monkeypatch.setattr(imapmail, "_open_imap", lambda host, port: FakeImap())
    monkeypatch.setattr(imapmail, "_open_smtp", lambda host, port, security: FakeSmtp())

    def resolve(host, port):
        if host not in HOSTS:
            raise MailAuthorizationError("mail server host name could not be resolved")
        return HOSTS[host]
    monkeypatch.setattr(imapmail, "_resolve", resolve)


@pytest.fixture
def service(tmp_path):
    db = Database(tmp_path / "m.db")
    vault = Vault(db, tmp_path / "k.key")
    return MailService(vault, "", "", "http://127.0.0.1:8765"), vault, db


def connect(service, provider="gmail", **kwargs):
    return service[0].connect_imap(provider, 1, "op", "me@gmail.com", kwargs.pop("password", PASSWORD), **kwargs)


def test_connect_validates_login_and_stores_only_in_vault(service):
    svc, vault, db = service
    out = connect(service, password="abcd efgh ijkl mnop")
    assert out == {"ok": True, "provider": "gmail", "account": "me@gmail.com", "method": "imap"}
    stored = json.loads(vault.get("mail:gmail:1"))
    assert stored["password"] == PASSWORD and stored["host"] == "imap.gmail.com" and stored["smtp_port"] == 465
    assert FakeImap.instances[0].calls[0] == ("login", "me@gmail.com") and FakeSmtp.instances[0].user == "me@gmail.com"
    assert PASSWORD not in json.dumps(db.query("SELECT * FROM audit_events"), default=str)
    assert PASSWORD not in json.dumps(svc.status(1))
    item = {row["provider"]: row for row in svc.status(1)}["gmail"]
    assert item["method"] == "imap" and item["connected"] and item["can_write"] and item["account"] == "me@gmail.com"


def test_rejected_login_stores_nothing(service):
    FakeImap.fail_login = True
    with pytest.raises(MailAuthorizationError):
        connect(service)
    assert service[1].get("mail:gmail:1") is None


@pytest.mark.parametrize("host,port", [("localhost", 993), ("127.0.0.1", 993), ("192.168.1.5", 993), ("10.0.0.2", 993),
                                       ("::1", 993), ("printer.local", 993), ("bad host.com", 993),
                                       ("sneaky.example.net", 993), ("mail.example.org", 143), ("mail.example.org", 70000),
                                       ("unknown.example.org", 993)])
def test_custom_host_validation_blocks_unsafe_targets(service, host, port):
    with pytest.raises(MailAuthorizationError):
        connect(service, "imap", host=host, port=port)
    assert service[1].get("mail:imap:1") is None


def test_other_imap_derives_smtp_and_connects(service):
    connect(service, "imap", host="mail.example.org")
    assert FakeImap.instances and service[0].status(1)[2]["connected"]


def test_messages_message_and_pagination_map_to_ui_shape(service):
    svc = service[0]
    connect(service)
    page = svc.messages("gmail", 1, "inbox", "offer", 1)
    assert page["next"] is None or page["next"] == "1"
    box = FakeImap.instances[-1]
    assert ("SEARCH", "ALL", "TEXT", '"offer"') in box.calls and ("select", "INBOX", True) in box.calls
    row = page["messages"][0]
    assert row["id"] == "inbox:77:6" and row["subject"] == "Offer" and row["is_read"] is False
    assert row["snippet"] == "Congrats" and row["sender"].startswith("Jane Doe")
    second = svc.messages("gmail", 1, "inbox", "", 1, page_token="1")["messages"][0]
    assert second["id"] == "inbox:77:5" and second["is_read"] is True
    full = svc.message("gmail", 1, "inbox:77:5")
    assert full["body_text"].strip() == "Hello there" and full["message_id_header"] == "<abc@example.com>"
    assert svc.messages("gmail", 1, "sent", "", 5)["messages"] == []
    starred = svc.messages("gmail", 1, "starred", "", 5)
    assert ("select", "[Gmail]/All Mail", True) in FakeImap.instances[-1].calls and starred["messages"]
    with pytest.raises(MailAuthorizationError):
        svc.message("gmail", 1, "inbox:1:5")  # stale UIDVALIDITY
    with pytest.raises(MailAuthorizationError):
        svc.message("gmail", 1, "../../etc")


def test_html_body_is_reduced_to_plain_text(service):
    connect(service)
    FakeImap.instances.clear()
    original = FakeImap.__init__

    def patched(self):
        original(self)
        self.mail["INBOX"][7] = (raw_message(html=True, body="Hi <b>there</b>"), "")
    FakeImap.__init__ = patched
    try:
        body = service[0].message("gmail", 1, "inbox:77:7")["body_text"]
    finally:
        FakeImap.__init__ = original
    assert "script" not in body.lower() and "alert" not in body and "<" not in body


def test_modify_actions(service):
    svc = service[0]
    connect(service)
    svc.modify("gmail", 1, "inbox:77:6", "mark_read")
    assert ("STORE", "6", "+FLAGS.SILENT", "(\\Seen)") in FakeImap.instances[-1].calls
    svc.modify("gmail", 1, "inbox:77:6", "unstar")
    assert ("STORE", "6", "-FLAGS.SILENT", "(\\Flagged)") in FakeImap.instances[-1].calls
    svc.modify("gmail", 1, "inbox:77:6", "trash")
    calls = FakeImap.instances[-1].calls
    assert ("COPY", "6", '"[Gmail]/Trash"') in calls and ("STORE", "6", "+FLAGS.SILENT", "(\\Deleted)") in calls
    svc.modify("gmail", 1, "inbox:77:6", "archive")  # Gmail: removing from INBOX archives into All Mail
    assert ("EXPUNGE", "6") in FakeImap.instances[-1].calls
    with pytest.raises(MailAuthorizationError):
        svc.modify("gmail", 1, "inbox:77:6", "delete_forever")


def test_send_and_draft(service):
    svc = service[0]
    connect(service)
    assert svc.send("gmail", 1, ["a@example.com"], "Hi", "Body", ["c@example.com"]) == {"id": None, "sent": True}
    sent = FakeSmtp.instances[-1].sent[0]
    assert sent["From"] == "me@gmail.com" and sent["To"] == "a@example.com" and sent["Cc"] == "c@example.com"
    assert FakeSmtp.instances[-1].quit_called
    svc.send("gmail", 1, ["jane@example.com"], "", "Thanks", reply_to_id="inbox:77:5")
    reply = FakeSmtp.instances[-1].sent[0]
    assert reply["Subject"] == "Re: Interview" and reply["In-Reply-To"] == "<abc@example.com>"
    draft = svc.create_draft("gmail", 1, ["a@example.com"], "Hi", "Body")
    assert draft == {"id": "drafts:77:9"}
    folder, flags, _data = FakeImap.instances[-1].appended[0]
    assert folder == '"[Gmail]/Drafts"' and flags == "(\\Draft)"
    with pytest.raises(MailAuthorizationError):
        svc.send("gmail", 1, ["a@example.com\r\nBcc: x@y.com"], "Hi", "Body")


def test_disconnect_and_not_connected(service):
    svc, vault, _db = service
    with pytest.raises(MailNotConnected):
        svc.messages("imap", 1)
    connect(service)
    svc.disconnect("gmail", 1, "op")
    assert vault.get("mail:gmail:1") is None
    with pytest.raises(MailError):
        svc.messages("gmail", 1)


def test_api_connect_viewer_forbidden_and_no_secret_in_responses(tmp_path):
    config = Config(home=tmp_path, host="127.0.0.1", port=0)
    with TestClient(create_app(config, start_worker=False), base_url="http://testserver") as client:
        client.post("/api/setup", json={"username": "admin", "password": "correct horse battery"})
        login = client.post("/api/login", json={"username": "admin", "password": "correct horse battery"})
        client.headers["X-CSRF-Token"] = login.json()["csrf"]
        assert client.post("/api/users", json={"username": "viewer1", "password": "another long passphrase", "role": "viewer"}).status_code == 200
        body = {"email": "me@gmail.com", "password": PASSWORD}
        ok = client.post("/api/mail/gmail/imap/connect", json=body)
        assert ok.status_code == 200 and PASSWORD not in ok.text
        status = client.get("/api/mail/status")
        assert PASSWORD not in status.text
        assert {r["provider"]: r["method"] for r in status.json()}["gmail"] == "imap"
        assert client.post("/api/mail/imap/imap/connect", json={**body, "host": "127.0.0.1"}).status_code == 400
        assert client.post("/api/mail/yahoo/imap/connect", json=body).status_code == 400
        assert client.get("/api/mail/gmail/messages").json()["messages"]
        assert PASSWORD not in json.dumps(client.get("/api/audit").json()) if client.get("/api/audit").status_code == 200 else True
        assert client.delete("/api/mail/gmail/connection").status_code == 200

        client.post("/api/logout")
        login = client.post("/api/login", json={"username": "viewer1", "password": "another long passphrase"})
        client.headers["X-CSRF-Token"] = login.json()["csrf"]
        assert client.post("/api/mail/gmail/imap/connect", json=body).status_code == 403
        assert client.put("/api/admin/mail-oauth", json={"gmail": "x"}).status_code == 403
        assert re.fullmatch(r"https?://.+/gmail/callback", client.get("/api/mail/setup-info").json()["redirect"]["gmail"])


def test_admin_oauth_save_keeps_other_provider(tmp_path):
    config = Config(home=tmp_path, host="127.0.0.1", port=0)
    with TestClient(create_app(config, start_worker=False), base_url="http://testserver") as client:
        client.post("/api/setup", json={"username": "admin", "password": "correct horse battery"})
        login = client.post("/api/login", json={"username": "admin", "password": "correct horse battery"})
        client.headers["X-CSRF-Token"] = login.json()["csrf"]
        assert client.put("/api/admin/mail-oauth", json={"microsoft": "ms-id", "gmail_secret": "s3cret", "gmail": "g-id.apps"}).status_code == 200
        assert client.put("/api/admin/mail-oauth", json={"gmail": "g-id.apps2"}).status_code == 200
        rows = {r["provider"]: r["configured"] for r in client.get("/api/mail/status").json()}
        assert rows["gmail"] and rows["microsoft"]
        assert "s3cret" not in client.get("/api/mail/setup-info").text
