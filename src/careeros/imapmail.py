"""App-password mailbox access over IMAP/SMTP (stdlib only, TLS only, certificates verified).

Used for Gmail/Outlook/other mailboxes when the user has not registered an OAuth app. The stored credential lives in the
Vault only. Message ids look like ``<folder>:<uidvalidity>:<uid>`` so an id can never address a different message after
the server renumbers a folder.
"""
from __future__ import annotations

import imaplib
import ipaddress
import re
import smtplib
import socket
import ssl
import time
from contextlib import contextmanager
from email import message_from_bytes, policy
from email.utils import formatdate, make_msgid, parseaddr

from .mail import ADDRESS_PATTERN, MailAuthorizationError, MailError, MailService

TIMEOUT = 20.0
SNIPPET_FETCH_BYTES = 8192
MAX_MESSAGE_BYTES = 10_000_000
FOLDER_KINDS = ("inbox", "sent", "drafts", "trash", "archive", "all")
PRESETS = {
    "gmail": {"host": "imap.gmail.com", "port": 993, "smtp_host": "smtp.gmail.com", "smtp_port": 465},
    "microsoft": {"host": "outlook.office365.com", "port": 993, "smtp_host": "smtp.office365.com", "smtp_port": 587},
}
SPECIAL_USE = {"sent": "\\sent", "drafts": "\\drafts", "trash": "\\trash", "archive": "\\archive", "all": "\\all"}
FOLDER_NAMES = {
    "sent": ("sent", "sent items", "sent mail", "[gmail]/sent mail", "inbox.sent"),
    "drafts": ("drafts", "[gmail]/drafts", "inbox.drafts"),
    "trash": ("trash", "deleted items", "deleted messages", "[gmail]/trash", "inbox.trash", "bin"),
    "archive": ("archive", "archives"),
    "all": ("[gmail]/all mail",),
}
HOST_LABEL = re.compile(r"^[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?$")
BLOCKED_SUFFIXES = (".local", ".localhost", ".internal", ".lan", ".home", ".corp", ".intranet")
ID_PATTERN = re.compile(r"^(inbox|sent|drafts|trash|archive|all):(\d{1,12}):(\d{1,12})$")


def _resolve(host: str, port: int) -> list[str]:
    try:
        return sorted({info[4][0] for info in socket.getaddrinfo(host, port, type=socket.SOCK_STREAM)})
    except OSError as exc:
        raise MailAuthorizationError("mail server host name could not be resolved") from exc


def _check_host(host: object, port: object, *, field: str = "host") -> tuple[str, int, list[str]]:
    """Reject malformed names and anything resolving to a loopback, private, link-local or otherwise non-public address."""
    if not isinstance(host, str):
        raise MailAuthorizationError(f"{field} must be a host name")
    name = host.strip().lower().rstrip(".")
    try:
        port_number = int(port)
    except (TypeError, ValueError):
        raise MailAuthorizationError(f"{field} port must be a number") from None
    if not 1 <= port_number <= 65535:
        raise MailAuthorizationError(f"{field} port must be between 1 and 65535")
    if not name or len(name) > 253 or name.startswith("[") or ":" in name:
        raise MailAuthorizationError(f"{field} is not a valid host name")
    try:
        literal = ipaddress.ip_address(name)
    except ValueError:
        literal = None
    if literal is None:
        labels = name.split(".")
        if len(labels) < 2 or not all(HOST_LABEL.fullmatch(label) for label in labels) or name.endswith(BLOCKED_SUFFIXES):
            raise MailAuthorizationError(f"{field} is not a valid public host name")
    addresses = [name] if literal is not None else _resolve(name, port_number)
    if not addresses:
        raise MailAuthorizationError("mail server host name could not be resolved")
    public = []
    for address in addresses:
        ip = ipaddress.ip_address(address)
        if getattr(ip, "ipv4_mapped", None):
            ip = ip.ipv4_mapped
        if not ip.is_global:
            raise MailAuthorizationError("mail servers on loopback or private network addresses are not allowed")
        public.append(str(ip))
    return name, port_number, public


def validate_host(host: object, port: object, *, field: str = "host") -> tuple[str, int]:
    name, port_number, _ = _check_host(host, port, field=field)
    return name, port_number


def _pinned_socket(host: str, port: int) -> socket.socket:
    """Connect to an address validated at connect time so a DNS answer cannot change between check and use."""
    _, port_number, addresses = _check_host(host, port)
    last: OSError | None = None
    for address in addresses:
        try:
            return socket.create_connection((address, port_number), timeout=TIMEOUT)
        except OSError as exc:
            last = exc
    raise last or OSError("no address to connect to")


def build_settings(provider: str, host: object = None, port: object = None, smtp_host: object = None,
                   smtp_port: object = None) -> dict[str, object]:
    preset = PRESETS.get(provider)
    if preset and not host:
        host, port, smtp_host, smtp_port = preset["host"], preset["port"], preset["smtp_host"], preset["smtp_port"]
    elif provider != "imap" and provider not in PRESETS:
        raise MailAuthorizationError("unsupported mail provider")
    if not host:
        raise MailAuthorizationError("enter the IMAP server host name")
    host, port = validate_host(host, port or 993, field="IMAP host")
    if port != 993 and port < 1024:
        raise MailAuthorizationError("IMAP must use TLS on port 993 (or a port of 1024 or higher)")
    if not smtp_host:
        smtp_host = "smtp." + host[5:] if host.startswith("imap.") else host
    smtp_host, smtp_port = validate_host(smtp_host, smtp_port or 465, field="SMTP host")
    if smtp_port not in (465, 587):
        raise MailAuthorizationError("SMTP must use TLS on port 465 or STARTTLS on port 587")
    return {"host": host, "port": port, "smtp_host": smtp_host, "smtp_port": smtp_port,
            "smtp_security": "ssl" if smtp_port == 465 else "starttls"}


class _PinnedImap(imaplib.IMAP4_SSL):
    def _create_socket(self, timeout):
        sock = _pinned_socket(self.host, self.port)
        return self.ssl_context.wrap_socket(sock, server_hostname=self.host)


class _PinnedSmtp(smtplib.SMTP):
    def _get_socket(self, host, port, timeout):
        return _pinned_socket(host, port)


class _PinnedSmtpSsl(smtplib.SMTP_SSL):
    def _get_socket(self, host, port, timeout):
        return self.context.wrap_socket(_pinned_socket(host, port), server_hostname=self._host)


def _open_imap(host: str, port: int) -> imaplib.IMAP4_SSL:
    return _PinnedImap(host, port, ssl_context=ssl.create_default_context(), timeout=TIMEOUT)


def _open_smtp(host: str, port: int, security: str) -> smtplib.SMTP:
    context = ssl.create_default_context()
    if security == "ssl":
        return _PinnedSmtpSsl(host, port, timeout=TIMEOUT, context=context)
    client = _PinnedSmtp(host, port, timeout=TIMEOUT)
    try:
        client.starttls(context=context)
    except Exception:
        client.close()
        raise
    return client


def check_credentials(email: object, password: object) -> tuple[str, str]:
    if not isinstance(email, str) or len(email) > 254 or not ADDRESS_PATTERN.fullmatch(email.strip()):
        raise MailAuthorizationError("enter a valid email address")
    if not isinstance(password, str) or not password or len(password) > 200:
        raise MailAuthorizationError("enter the app password")
    if not password.isascii() or any(ord(c) < 32 or ord(c) == 127 for c in password):
        raise MailAuthorizationError("the password contains characters this mail login cannot use")
    return email.strip(), password


def _quote(name: str) -> str:
    if any(c in name for c in "\r\n\x00"):
        raise MailError("invalid mailbox name")
    return '"' + name.replace("\\", "\\\\").replace('"', '\\"') + '"'


def _clean(value: object, limit: int) -> str:
    return re.sub(r"[\x00-\x1f\x7f]+", " ", str(value or "")).strip()[:limit]


def _records(data: object) -> list[dict[str, bytes]]:
    records: list[dict[str, bytes]] = []
    for item in data or []:
        if isinstance(item, tuple):
            records.append({"meta": bytes(item[0]), "raw": bytes(item[1]) if len(item) > 1 else b""})
        elif isinstance(item, (bytes, bytearray)):
            if re.match(rb"^\d+ \(", item):
                records.append({"meta": bytes(item), "raw": b""})
            elif records and item.strip() not in (b"", b")"):
                records[-1]["meta"] += b" " + bytes(item)
    return records


def _uid(meta: bytes) -> int | None:
    found = re.search(rb"UID (\d+)", meta)
    return int(found.group(1)) if found else None


def _sender_email(msg) -> str:
    return _clean(parseaddr(str(msg.get("from") or ""))[1], 254)


def _body_text(msg) -> str:
    try:
        part = msg.get_body(preferencelist=("plain", "html"))
    except Exception:
        return ""
    if part is None:
        return ""
    try:
        content = part.get_content()
    except Exception:
        content = (part.get_payload(decode=True) or b"").decode("utf-8", errors="replace")
    content = str(content)
    if part.get_content_type() == "text/html":
        content = MailService._plain_from_html(content)
    return content


class ImapMailbox:
    def __init__(self, settings: dict) -> None:
        self.email = str(settings["email"])
        self.password = str(settings["password"])
        self.host, self.port = str(settings["host"]), int(settings["port"])
        self.smtp_host, self.smtp_port = str(settings["smtp_host"]), int(settings["smtp_port"])
        self.smtp_security = "ssl" if settings.get("smtp_security") == "ssl" else "starttls"

    # ---------- connection ----------
    @contextmanager
    def _session(self):
        validate_host(self.host, self.port)
        conn = None
        try:
            try:
                conn = _open_imap(self.host, self.port)
                conn.login(self.email, self.password)
            except imaplib.IMAP4.error as exc:
                raise MailAuthorizationError(
                    "the mail server rejected the login; check the app password and that IMAP is enabled") from exc
            except (OSError, ssl.SSLError, EOFError) as exc:
                raise MailError("could not reach the mail server over TLS; check the host and port") from exc
            try:
                yield conn
            except MailError:
                raise
            except (imaplib.IMAP4.error, OSError, ssl.SSLError, EOFError) as exc:
                raise MailError("the mail server request failed; try again") from exc
        finally:
            if conn is not None:
                try:
                    conn.logout()
                except Exception:
                    pass

    def verify(self) -> None:
        with self._session():
            pass
        with self._smtp():
            pass

    @contextmanager
    def _smtp(self):
        validate_host(self.smtp_host, self.smtp_port, field="SMTP host")
        client = None
        try:
            try:
                client = _open_smtp(self.smtp_host, self.smtp_port, self.smtp_security)
                client.login(self.email, self.password)
            except smtplib.SMTPAuthenticationError as exc:
                raise MailAuthorizationError("the SMTP server rejected the login; check the app password") from exc
            except (smtplib.SMTPException, OSError, ssl.SSLError) as exc:
                raise MailError("could not reach the SMTP server over TLS; check the host and port") from exc
            yield client
        finally:
            if client is not None:
                try:
                    client.quit()
                except Exception:
                    pass

    # ---------- folders ----------
    @staticmethod
    def _folders(conn) -> dict[str, str]:
        typ, data = conn.list()
        found: dict[str, str] = {"inbox": "INBOX"}
        if typ != "OK":
            return found
        entries = []
        for line in data or []:
            raw = line[0] if isinstance(line, tuple) else line
            if not isinstance(raw, (bytes, bytearray)):
                continue
            match = re.match(rb'^\((?P<flags>[^)]*)\) (?:"(?:[^"\\]|\\.)*"|NIL) (?P<name>.+)$', bytes(raw))
            if not match:
                continue
            name = match.group("name").decode("utf-8", errors="replace").strip()
            if name.startswith('"') and name.endswith('"') and len(name) >= 2:
                name = re.sub(r"\\(.)", r"\1", name[1:-1])
            flags = match.group("flags").decode("ascii", errors="replace").lower().split()
            if "\\noselect" not in flags and "\\nonexistent" not in flags:
                entries.append((name, flags))
        for kind, flag in SPECIAL_USE.items():
            hit = next((n for n, f in entries if flag in f), None)
            if hit is None:
                hit = next((n for n, _f in entries if n.lower() in FOLDER_NAMES[kind]), None)
            if hit:
                found[kind] = hit
        return found

    @staticmethod
    def _select(conn, name: str, readonly: bool) -> int:
        typ, _data = conn.select(_quote(name), readonly)
        if typ != "OK":
            raise MailError("the mail folder could not be opened")
        try:
            _typ, values = conn.response("UIDVALIDITY")
            return int(values[0]) if values and values[0] else 0
        except (TypeError, ValueError, IndexError):
            return 0

    # ---------- reading ----------
    def _summary(self, kind: str, validity: int, uid: int, meta: bytes, raw: bytes) -> dict[str, object]:
        msg = message_from_bytes(raw, policy=policy.default)
        flags = re.search(rb"FLAGS \(([^)]*)\)", meta)
        seen = bool(flags and b"\\seen" in flags.group(1).lower())
        snippet = re.sub(r"\s+", " ", _body_text(msg)).strip()[:300]
        return {"id": f"{kind}:{validity}:{uid}", "thread_id": "",
                "sender": _clean(msg.get("from"), 500), "sender_email": _sender_email(msg), "to": _clean(msg.get("to"), 500),
                "subject": _clean(msg.get("subject"), 500) or "(no subject)",
                "received_at": _clean(msg.get("date"), 500), "is_read": seen, "snippet": snippet}

    def messages(self, folder: str, query: str, limit: int, page_token: str | None) -> dict[str, object]:
        if query and not query.isascii():
            raise MailAuthorizationError("IMAP search supports plain ASCII text only")
        if any(c in query for c in "\r\n\x00"):
            raise MailAuthorizationError("query must not contain newlines")
        offset = 0
        if page_token:
            if not re.fullmatch(r"\d{1,6}", page_token):
                raise MailAuthorizationError("invalid page token")
            offset = int(page_token)
        with self._session() as conn:
            folders = self._folders(conn)
            kind = {"starred": "all"}.get(folder, folder)
            if kind not in folders:
                if folder not in ("all", "starred"):
                    return {"messages": [], "next": None}
                kind = "inbox"
            validity = self._select(conn, folders[kind], True)
            criteria = ["FLAGGED"] if folder == "starred" else ["ALL"]
            if query:
                criteria = criteria + ["TEXT", _quote(query)]
            typ, data = conn.uid("SEARCH", *criteria)
            if typ != "OK":
                raise MailError("the mail server could not search this folder")
            uids = sorted((int(u) for u in (data[0] or b"").split() if u.isdigit()), reverse=True)
            page = uids[offset:offset + limit]
            rows: list[dict[str, object]] = []
            if page:
                typ, fetched = conn.uid("FETCH", ",".join(map(str, page)),
                                        f"(UID FLAGS BODY.PEEK[]<0.{SNIPPET_FETCH_BYTES}>)")
                if typ != "OK":
                    raise MailError("the mail server could not return the messages")
                by_uid = {}
                for record in _records(fetched):
                    uid = _uid(record["meta"])
                    if uid is not None:
                        by_uid[uid] = record
                for uid in page:
                    if uid in by_uid:
                        rows.append(self._summary(kind, validity, uid, by_uid[uid]["meta"], by_uid[uid]["raw"]))
            more = offset + limit < len(uids)
            return {"messages": rows, "next": str(offset + limit) if more else None}

    def _locate(self, conn, message_id: str, readonly: bool) -> tuple[str, str, int, dict[str, str]]:
        found = ID_PATTERN.fullmatch(message_id or "")
        if not found:
            raise MailAuthorizationError("invalid message id")
        kind, validity, uid = found.group(1), int(found.group(2)), found.group(3)
        folders = self._folders(conn)
        if kind not in folders:
            raise MailError("the mail folder for this message no longer exists")
        if self._select(conn, folders[kind], readonly) != validity:
            raise MailAuthorizationError("this message id is stale; refresh the list")
        return kind, uid, validity, folders

    def message(self, message_id: str) -> dict[str, object]:
        with self._session() as conn:
            kind, uid, validity, _folders = self._locate(conn, message_id, True)
            typ, sized = conn.uid("FETCH", uid, "(RFC822.SIZE)")
            size = re.search(rb"RFC822\.SIZE (\d+)", b" ".join(x if isinstance(x, bytes) else b"" for x in sized or []))
            if size and int(size.group(1)) > MAX_MESSAGE_BYTES:
                raise MailError("this message is too large to open here")
            typ, fetched = conn.uid("FETCH", uid, "(UID FLAGS BODY.PEEK[])")
            records = _records(fetched) if typ == "OK" else []
            if not records or not records[0]["raw"]:
                raise MailError("message not found")
            record = records[0]
            msg = message_from_bytes(record["raw"], policy=policy.default)
            summary = self._summary(kind, validity, int(uid), record["meta"], b"")
            return {"id": message_id, "thread_id": "",
                    "sender": _clean(msg.get("from"), 500), "sender_email": _sender_email(msg), "to": _clean(msg.get("to"), 500),
                    "cc": _clean(msg.get("cc"), 500), "subject": _clean(msg.get("subject"), 500) or "(no subject)",
                    "received_at": _clean(msg.get("date"), 500), "is_read": summary["is_read"],
                    "body_text": _body_text(msg)[:50_000],
                    "message_id_header": _clean(msg.get("message-id"), 500),
                    "references": _clean(msg.get("references"), 2000), "web_link": ""}

    def _reply_context(self, message_id: str) -> dict[str, str]:
        with self._session() as conn:
            _kind, uid, _validity, _folders = self._locate(conn, message_id, True)
            typ, fetched = conn.uid("FETCH", uid, "(BODY.PEEK[HEADER.FIELDS (MESSAGE-ID REFERENCES SUBJECT)])")
            records = _records(fetched) if typ == "OK" else []
            if not records:
                raise MailError("message not found")
            msg = message_from_bytes(records[0]["raw"], policy=policy.default)
            return {"message_id": _clean(msg.get("message-id"), 500), "references": _clean(msg.get("references"), 2000),
                    "subject": _clean(msg.get("subject"), 500), "thread_id": ""}

    # ---------- writing ----------
    def _compose(self, to, cc, subject, body, reply_to_id):
        context = self._reply_context(reply_to_id) if reply_to_id else None
        original = MailService._header_value(context.get("subject", ""), "subject") if context else ""
        effective = MailService._mail_subject(subject, original)
        MailService._header_value(effective, "subject")
        if len(effective) > 300:
            raise MailAuthorizationError("subject must be at most 300 characters")
        msg = MailService._mime_message(to, cc, effective, body, context)
        msg["From"] = self.email
        msg["Date"] = formatdate(localtime=True)
        msg["Message-ID"] = make_msgid(domain=self.email.rsplit("@", 1)[-1])
        return msg

    def send(self, to, cc, subject, body, reply_to_id=None) -> dict[str, object]:
        msg = self._compose(to, cc, subject, body, reply_to_id)
        with self._smtp() as client:
            try:
                client.send_message(msg)
            except smtplib.SMTPRecipientsRefused as exc:
                raise MailAuthorizationError("the mail server refused every recipient") from exc
            except (smtplib.SMTPException, OSError) as exc:
                raise MailError("the mail server did not accept the message") from exc
        return {"id": None, "sent": True}

    def create_draft(self, to, cc, subject, body, reply_to_id=None) -> dict[str, str]:
        msg = self._compose(to, cc, subject, body, reply_to_id)
        with self._session() as conn:
            folders = self._folders(conn)
            if "drafts" not in folders:
                raise MailError("this mailbox has no Drafts folder")
            typ, data = conn.append(_quote(folders["drafts"]), "(\\Draft)", imaplib.Time2Internaldate(time.time()),
                                    msg.as_bytes())
            if typ != "OK":
                raise MailError("the mail server did not accept the draft")
            found = re.search(rb"APPENDUID (\d+) (\d+)", b" ".join(x for x in data or [] if isinstance(x, bytes)))
            return {"id": f"drafts:{found.group(1).decode()}:{found.group(2).decode()}" if found else "draft"}

    @staticmethod
    def _expunge(conn, uid: str) -> None:
        caps = {str(c).upper() for c in getattr(conn, "capabilities", ())}
        if "UIDPLUS" in caps:
            conn.uid("EXPUNGE", uid)
        else:
            conn.expunge()

    def _move(self, conn, uid: str, destination: str, *, keep_source: bool = False) -> None:
        caps = {str(c).upper() for c in getattr(conn, "capabilities", ())}
        if "MOVE" in caps and not keep_source:
            typ, _ = conn.uid("MOVE", uid, _quote(destination))
            if typ != "OK":
                raise MailError("the mail server could not move the message")
            return
        typ, _ = conn.uid("COPY", uid, _quote(destination))
        if typ != "OK":
            raise MailError("the mail server could not copy the message")
        if not keep_source:
            conn.uid("STORE", uid, "+FLAGS.SILENT", "(\\Deleted)")
            self._expunge(conn, uid)

    def modify(self, message_id: str, action: str) -> dict[str, bool]:
        with self._session() as conn:
            kind, uid, _validity, folders = self._locate(conn, message_id, False)
            flag_actions = {"mark_read": ("+", "\\Seen"), "mark_unread": ("-", "\\Seen"),
                            "star": ("+", "\\Flagged"), "unstar": ("-", "\\Flagged")}
            if action in flag_actions:
                sign, flag = flag_actions[action]
                typ, _ = conn.uid("STORE", uid, f"{sign}FLAGS.SILENT", f"({flag})")
                if typ != "OK":
                    raise MailError("the mail server could not update the message")
            elif action == "trash":
                if "trash" not in folders:
                    raise MailError("this mailbox has no Trash folder")
                if kind != "trash":
                    self._move(conn, uid, folders["trash"])
            elif action == "archive":
                if kind in ("archive", "all"):
                    pass
                elif "archive" in folders:
                    self._move(conn, uid, folders["archive"])
                elif "all" in folders and kind == "inbox":
                    # Gmail: removing a message from INBOX archives it into All Mail
                    conn.uid("STORE", uid, "+FLAGS.SILENT", "(\\Deleted)")
                    self._expunge(conn, uid)
                else:
                    raise MailError("this mailbox has no Archive folder")
            elif action == "move_to_inbox":
                if kind != "inbox":
                    self._move(conn, uid, folders["inbox"], keep_source=(kind == "all"))
            else:
                raise MailAuthorizationError("unsupported mail action")
        return {"ok": True}
