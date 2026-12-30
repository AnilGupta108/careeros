from __future__ import annotations

import base64
import hashlib
import html
import json
import math
import re
import secrets
import threading
import time
from dataclasses import dataclass
from email.message import EmailMessage
from email.utils import parseaddr
from html.parser import HTMLParser
from urllib.parse import quote, urlencode, urlparse

import httpx

from .security import Vault

REQUEST_TIMEOUT = 15.0
OAUTH_STATE_TTL = 600
MAX_MESSAGES = 50
GOOGLE_SCOPE = "https://www.googleapis.com/auth/gmail.metadata"
GOOGLE_FULL_SCOPE = "https://www.googleapis.com/auth/gmail.modify"
MICROSOFT_SCOPE = "https://graph.microsoft.com/Mail.ReadBasic"
MICROSOFT_FULL_READ_SCOPE = "https://graph.microsoft.com/Mail.ReadWrite"
MICROSOFT_FULL_SEND_SCOPE = "https://graph.microsoft.com/Mail.Send"
MICROSOFT_SCOPES = f"{MICROSOFT_SCOPE} offline_access"
MICROSOFT_FULL_SCOPES = f"{MICROSOFT_FULL_READ_SCOPE} {MICROSOFT_FULL_SEND_SCOPE} offline_access"
ADDRESS_PATTERN = re.compile(
    r"^[A-Za-z0-9!#$%&'*+/=?^_`{|}~-]+(?:\.[A-Za-z0-9!#$%&'*+/=?^_`{|}~-]+)*@"
    r"[A-Za-z0-9](?:[A-Za-z0-9-]{0,61}[A-Za-z0-9])?"
    r"(?:\.[A-Za-z0-9](?:[A-Za-z0-9-]{0,61}[A-Za-z0-9])?)+$"
)


class MailError(Exception):
    status_code = 502


class MailNotConfigured(MailError):
    status_code = 503


class MailNotConnected(MailError):
    status_code = 409


class MailAuthorizationError(MailError):
    status_code = 400


class MailPermissionError(MailError):
    status_code = 403

    def __init__(self) -> None:
        super().__init__("reconnect the mailbox with full access to use this feature")


@dataclass(frozen=True)
class PendingAuthorization:
    provider: str
    user_id: int
    actor: str
    access: str
    verifier: str
    redirect_uri: str
    expires_at: float


class MailService:
    def __init__(
        self,
        vault: Vault,
        google_client_id: str,
        microsoft_client_id: str,
        redirect_base: str,
    ) -> None:
        self.vault = vault
        self.client_ids = {
            "gmail": google_client_id.strip(),
            "microsoft": microsoft_client_id.strip(),
        }
        self.redirect_base = self._validate_redirect_base(redirect_base)
        self._pending: dict[str, PendingAuthorization] = {}
        self._imap_attempts: dict[int, list[float]] = {}
        self._lock = threading.Lock()

    @staticmethod
    def _validate_redirect_base(value: str) -> str:
        parsed = urlparse(value)
        loopback = parsed.hostname in ("127.0.0.1", "localhost", "::1")
        if (
            parsed.scheme not in ("http", "https")
            or not parsed.hostname
            or parsed.username
            or parsed.password
            or parsed.query
            or parsed.fragment
            or (parsed.scheme == "http" and not loopback)
        ):
            raise ValueError("mail OAuth redirect base must use HTTPS or a loopback HTTP address")
        return value.rstrip("/")

    def _provider(self, provider: str, access: str = "metadata") -> dict[str, str]:
        if access not in ("metadata", "full"):
            raise MailAuthorizationError("access must be metadata or full")
        if provider == "gmail":
            return {"authorize_url": "https://accounts.google.com/o/oauth2/v2/auth",
                    "token_url": "https://oauth2.googleapis.com/token",
                    "scope": GOOGLE_FULL_SCOPE if access == "full" else GOOGLE_SCOPE}
        if provider == "microsoft":
            return {"authorize_url": "https://login.microsoftonline.com/common/oauth2/v2.0/authorize",
                    "token_url": "https://login.microsoftonline.com/common/oauth2/v2.0/token",
                    "scope": MICROSOFT_FULL_SCOPES if access == "full" else MICROSOFT_SCOPES}
        raise MailAuthorizationError("unsupported mail provider")

    def status(self, user_id: int) -> list[dict[str, object]]:
        result = []
        for provider in ("gmail", "microsoft", "imap"):
            raw = self.vault.get(self._credential_name(provider, user_id))
            access, method, account, needs_reconnect = None, "oauth", "", False
            if raw is not None:
                try:
                    stored = json.loads(raw)
                    if isinstance(stored, dict) and stored.get("method") == "imap":
                        method, access = "imap", "full"
                        account = str(stored.get("email") or "")[:254]
                    elif isinstance(stored, dict):
                        candidate = stored.get("access", "metadata")
                        if candidate in ("metadata", "full"):
                            access = candidate
                        needs_reconnect = bool(stored.get("needs_reconnect"))
                        expires_at = stored.get("expires_at")
                        if not stored.get("refresh_token") and isinstance(expires_at, (int, float)):
                            needs_reconnect = needs_reconnect or expires_at <= time.time()
                except (TypeError, ValueError):
                    pass
            result.append({"provider": provider, "configured": provider == "imap" or bool(self.client_ids[provider]),
                           "connected": raw is not None, "access": access, "can_write": access == "full",
                           "needs_reconnect": needs_reconnect, "method": method, "account": account,
                           "imap_available": True})
        return result

    @staticmethod
    def _credential_name(provider: str, user_id: int) -> str:
        return f"mail:{provider}:{user_id}"

    def _check_provider(self, provider: str) -> None:
        if provider != "imap":
            self._provider(provider)

    def _imap_box(self, provider: str, user_id: int):
        """Return an ImapMailbox when this provider is connected with an app password, else None."""
        raw = self.vault.get(self._credential_name(provider, user_id))
        if raw is None:
            if provider == "imap":
                raise MailNotConnected("mailbox is not connected")
            return None
        try:
            stored = json.loads(raw)
        except (TypeError, ValueError):
            return None
        if not isinstance(stored, dict) or stored.get("method") != "imap":
            if provider == "imap":
                raise MailError("stored mailbox credentials are invalid; disconnect and reconnect")
            return None
        from .imapmail import ImapMailbox
        try:
            return ImapMailbox(stored)
        except (KeyError, TypeError, ValueError) as exc:
            raise MailError("stored mailbox credentials are invalid; disconnect and reconnect") from exc

    def connect_imap(self, provider: str, user_id: int, actor: str, email: object, password: object,
                     host: object = None, port: object = None, smtp_host: object = None,
                     smtp_port: object = None) -> dict[str, object]:
        from .imapmail import ImapMailbox, build_settings, check_credentials
        now = time.time()
        with self._lock:
            attempts = [t for t in self._imap_attempts.get(user_id, []) if t > now - 600]
            if len(attempts) >= 10:
                raise MailError("too many sign-in attempts; wait a few minutes and try again")
            self._imap_attempts[user_id] = attempts + [now]
        email, password = check_credentials(email, password)
        if provider == "gmail":
            password = password.replace(" ", "")  # Google shows app passwords in four groups
        settings = build_settings(provider, host, port, smtp_host, smtp_port)
        stored = {"method": "imap", "access": "full", "email": email, "password": password, **settings}
        ImapMailbox(stored).verify()
        self.vault.put(self._credential_name(provider, user_id), provider,
                       json.dumps(stored, separators=(",", ":")), actor)
        return {"ok": True, "provider": provider, "account": email, "method": "imap"}

    def begin_authorization(self, provider: str, user_id: int, actor: str, access: str = "full") -> str:
        details = self._provider(provider, access)
        client_id = self.client_ids[provider]
        if not client_id:
            raise MailNotConfigured(f"{provider} OAuth client ID is not configured")

        state = secrets.token_urlsafe(32)
        verifier = secrets.token_urlsafe(64)
        challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode("ascii")).digest()).rstrip(b"=").decode("ascii")
        redirect_uri = f"{self.redirect_base}/api/mail/oauth/{provider}/callback"
        pending = PendingAuthorization(
            provider=provider,
            user_id=user_id,
            actor=actor,
            access=access,
            verifier=verifier,
            redirect_uri=redirect_uri,
            expires_at=time.time() + OAUTH_STATE_TTL,
        )
        with self._lock:
            now = time.time()
            self._pending = {key: value for key, value in self._pending.items() if value.expires_at > now}
            self._pending[state] = pending

        params = {
            "client_id": client_id,
            "redirect_uri": redirect_uri,
            "response_type": "code",
            "response_mode": "query",
            "scope": details["scope"],
            "state": state,
            "code_challenge": challenge,
            "code_challenge_method": "S256",
        }
        if provider == "gmail":
            params.update({"access_type": "offline", "prompt": "consent"})
        return f"{details['authorize_url']}?{urlencode(params)}"

    def cancel_authorization(self, provider: str, state: str) -> None:
        self._take_pending(provider, state)

    def complete_authorization(self, provider: str, state: str, code: str) -> None:
        if not code:
            raise MailAuthorizationError("authorization response did not include a code")
        pending = self._take_pending(provider, state)
        details = self._provider(provider, pending.access)
        payload = {
            "client_id": self.client_ids[provider],
            "code": code,
            "code_verifier": pending.verifier,
            "grant_type": "authorization_code",
            "redirect_uri": pending.redirect_uri,
        }
        if provider == "microsoft":
            payload["scope"] = details["scope"]
        secret = self.vault.get(f"mail:client_secret:{provider}") if provider == "gmail" else None
        if secret:
            payload["client_secret"] = secret
        response = self._request_json("POST", details["token_url"], data=payload)
        token = self._validated_token(provider, response, pending.access)
        self.vault.put(
            self._credential_name(provider, pending.user_id),
            provider,
            json.dumps(token, separators=(",", ":")),
            pending.actor,
        )

    def disconnect(self, provider: str, user_id: int, actor: str) -> None:
        self._check_provider(provider)
        self.vault.delete(self._credential_name(provider, user_id), actor)

    def _full_access_token(self, provider: str, user_id: int) -> str:
        raw = self.vault.get(self._credential_name(provider, user_id))
        if raw is None:
            raise MailNotConnected(f"{provider} mailbox is not connected")
        try:
            token = json.loads(raw)
        except (TypeError, ValueError) as exc:
            raise MailError("stored provider authorization is invalid; disconnect and reconnect") from exc
        if not isinstance(token, dict) or token.get("access", "metadata") != "full":
            raise MailPermissionError()
        return self._access_token(provider, user_id)

    @staticmethod
    def _header_value(value: str, name: str) -> str:
        if "\r" in value or "\n" in value:
            raise MailAuthorizationError(f"{name} must not contain newlines")
        return value

    @classmethod
    def _validate_message_input(cls, to: list[str], subject: str, body: str,
                                cc: list[str] | None) -> tuple[list[str], list[str]]:
        if not isinstance(to, list) or not to:
            raise MailAuthorizationError("to must contain at least one email address")
        if cc is None:
            cc = []
        if not isinstance(cc, list) or len(to) + len(cc) > 20:
            raise MailAuthorizationError("to and cc may contain at most 20 email addresses")
        if any(not isinstance(a, str) or not ADDRESS_PATTERN.fullmatch(a) for a in to + cc):
            raise MailAuthorizationError("to and cc must contain valid email addresses")
        if not isinstance(subject, str) or len(subject) > 300:
            raise MailAuthorizationError("subject must be a string of at most 300 characters")
        if not isinstance(body, str) or len(body) > 100_000:
            raise MailAuthorizationError("body must be a string of at most 100000 characters")
        cls._header_value(subject, "subject")
        for address in to + cc:
            cls._header_value(address, "email address")
        return to, cc

    @staticmethod
    def _graph_recipients(addresses: list[str]) -> list[dict[str, dict[str, str]]]:
        return [{"emailAddress": {"address": address}} for address in addresses]

    @staticmethod
    def _mail_subject(subject: str, original_subject: str = "") -> str:
        value = subject or (f"Re: {original_subject}" if original_subject else "")
        if original_subject and not value.casefold().startswith("re:"):
            value = f"Re: {value}"
        return value

    def messages(self, provider: str, user_id: int, folder: str = "inbox", query: str = "",
                 limit: int = 20, page_token: str | None = None) -> dict[str, object]:
        self._check_provider(provider)
        if folder not in {"inbox", "sent", "drafts", "trash", "archive", "all", "starred"}:
            raise MailAuthorizationError("unsupported mail folder")
        if not 1 <= limit <= MAX_MESSAGES:
            raise MailAuthorizationError(f"limit must be between 1 and {MAX_MESSAGES}")
        if not isinstance(query, str):
            raise MailAuthorizationError("query must be a string")
        box = self._imap_box(provider, user_id)
        if box:
            return box.messages(folder, query, limit, page_token)
        token = self._full_access_token(provider, user_id)
        if provider == "gmail":
            labels = {"inbox": "INBOX", "sent": "SENT", "drafts": "DRAFT",
                      "trash": "TRASH", "starred": "STARRED"}
            params: dict[str, object] = {"maxResults": limit}
            if folder in labels:
                params["labelIds"] = labels[folder]
            elif folder == "archive":
                params["q"] = "-in:inbox -in:sent -in:drafts -in:trash"
            if query:
                params["q"] = f"{params['q']} {query}" if "q" in params else query
            if page_token:
                params["pageToken"] = page_token
            data = self._request_json("GET", "https://gmail.googleapis.com/gmail/v1/users/me/messages",
                headers={"Authorization": f"Bearer {token}", "Accept": "application/json"}, params=params)
            refs = data.get("messages", [])
            if not isinstance(refs, list):
                raise MailError("Gmail returned an invalid message list")
            rows = [self._gmail_message_summary(token, item) for item in refs[:limit]]
            next_token = data.get("nextPageToken")
            return {"messages": rows, "next": next_token if isinstance(next_token, str) else None}
        folders = {"inbox": "inbox", "sent": "sentitems", "drafts": "drafts",
                   "trash": "deleteditems", "archive": "archive", "all": "messages", "starred": "messages"}
        url = f"https://graph.microsoft.com/v1.0/me/mailFolders/{folders[folder]}/messages"
        if folder in ("all", "starred"):
            url = "https://graph.microsoft.com/v1.0/me/messages"
        params = {"$top": limit, "$select": "id,conversationId,from,toRecipients,subject,receivedDateTime,isRead,bodyPreview"}
        headers = {"Authorization": f"Bearer {token}", "Accept": "application/json"}
        if query:
            escaped_query = query.replace("\\", "\\\\").replace('"', r'\"')
            params["$search"] = f'"{escaped_query}"'
        if folder == "starred" and not query:
            params["$filter"] = "flag/flagStatus eq 'flagged'"
        if not query:
            params["$orderby"] = "receivedDateTime desc"
        if page_token:
            parsed = urlparse(page_token)
            if parsed.scheme != "https" or parsed.hostname != "graph.microsoft.com":
                raise MailAuthorizationError("invalid Microsoft Graph page token")
            url, params = page_token, {}
        data = self._request_json("GET", url, headers=headers, params=params)
        items = data.get("value")
        if not isinstance(items, list):
            raise MailError("Microsoft Graph returned an invalid message list")
        if folder == "starred" and query:
            items = [item for item in items if isinstance(item, dict)
                     and isinstance(item.get("flag"), dict)
                     and item["flag"].get("flagStatus") == "flagged"]
        rows = [self._microsoft_message_summary(item) for item in items[:limit]]
        next_token = data.get("@odata.nextLink")
        return {"messages": rows, "next": next_token if isinstance(next_token, str) else None}

    @staticmethod
    def _gmail_headers(payload: object) -> dict[str, str]:
        raw = payload.get("headers", []) if isinstance(payload, dict) else []
        if not isinstance(raw, list):
            raise MailError("Gmail returned invalid message metadata")
        return {str(h.get("name", "")).casefold(): str(h.get("value", ""))
                for h in raw if isinstance(h, dict)}

    @staticmethod
    def _gmail_parts(payload: object):
        if not isinstance(payload, dict):
            return
        yield payload
        parts = payload.get("parts", [])
        if isinstance(parts, list):
            for part in parts:
                yield from MailService._gmail_parts(part)

    @staticmethod
    def _decode_gmail_part(part: dict) -> str:
        body = part.get("body")
        data = body.get("data") if isinstance(body, dict) else None
        if not isinstance(data, str):
            return ""
        try:
            return base64.urlsafe_b64decode(data + "=" * (-len(data) % 4)).decode("utf-8", errors="replace")
        except (ValueError, TypeError):
            return ""

    @staticmethod
    def _plain_from_html(source: str) -> str:
        class TextExtractor(HTMLParser):
            def __init__(self) -> None:
                super().__init__(convert_charrefs=True)
                self.output: list[str] = []
                self.ignored: list[str] = []
            def handle_starttag(self, tag: str, _attrs: list[tuple[str, str | None]]) -> None:
                tag = tag.casefold()
                if tag in ("script", "style"):
                    self.ignored.append(tag)
                elif not self.ignored and tag in ("br", "p", "div", "li"):
                    self.output.append("\n")
            def handle_endtag(self, tag: str) -> None:
                tag = tag.casefold()
                if self.ignored:
                    if tag == self.ignored[-1]:
                        self.ignored.pop()
                elif tag in ("p", "div", "li"):
                    self.output.append("\n")
            def handle_data(self, data: str) -> None:
                if not self.ignored:
                    self.output.append(data)
        parser = TextExtractor()
        parser.feed(source)
        text = html.unescape("".join(parser.output))
        text = re.sub(r"[\t\f\v ]+", " ", text)
        text = re.sub(r" *\n *", "\n", text)
        return re.sub(r"\n{3,}", "\n\n", text).strip()[:50_000]

    @staticmethod
    def _gmail_message_summary(access_token: str, item: object) -> dict[str, object]:
        if not isinstance(item, dict) or not isinstance(item.get("id"), str):
            raise MailError("Gmail returned an invalid message reference")
        message_id = item["id"]
        detail = MailService._request_json("GET",
            f"https://gmail.googleapis.com/gmail/v1/users/me/messages/{quote(message_id, safe='')}",
            headers={"Authorization": f"Bearer {access_token}", "Accept": "application/json"},
            params=[("format", "metadata"), ("metadataHeaders", "From"), ("metadataHeaders", "To"),
                    ("metadataHeaders", "Subject"), ("metadataHeaders", "Date")])
        headers = MailService._gmail_headers(detail.get("payload"))
        labels = detail.get("labelIds", [])
        sender = headers.get("from", "")[:500]
        return {"id": message_id[:256], "thread_id": str(detail.get("threadId") or "")[:256],
                "sender": sender, "sender_email": parseaddr(sender)[1][:254], "to": headers.get("to", "")[:500],
                "subject": headers.get("subject", "(no subject)")[:500],
                "received_at": headers.get("date", "")[:500],
                "is_read": isinstance(labels, list) and "UNREAD" not in labels,
                "snippet": str(detail.get("snippet") or "")[:300]}

    @staticmethod
    def _graph_address_list(value: object) -> str:
        if not isinstance(value, list):
            return ""
        result = []
        for recipient in value:
            address = recipient.get("emailAddress", {}) if isinstance(recipient, dict) else {}
            if isinstance(address, dict):
                result.append(str(address.get("name") or address.get("address") or ""))
        return ", ".join(item for item in result if item)[:500]

    @staticmethod
    def _microsoft_message_summary(item: object) -> dict[str, object]:
        if not isinstance(item, dict) or not isinstance(item.get("id"), str):
            raise MailError("Microsoft Graph returned an invalid message")
        sender = item.get("from")
        address = sender.get("emailAddress", {}) if isinstance(sender, dict) else {}
        if not isinstance(address, dict):
            address = {}
        return {"id": item["id"][:256], "thread_id": str(item.get("conversationId") or "")[:256],
                "sender": str(address.get("name") or address.get("address") or "")[:500],
                "sender_email": str(address.get("address") or "")[:254],
                "to": MailService._graph_address_list(item.get("toRecipients")),
                "subject": str(item.get("subject") or "(no subject)")[:500],
                "received_at": str(item.get("receivedDateTime") or "")[:500],
                "is_read": bool(item.get("isRead", True)),
                "snippet": str(item.get("bodyPreview") or "")[:300]}

    def message(self, provider: str, user_id: int, message_id: str) -> dict[str, object]:
        self._check_provider(provider)
        box = self._imap_box(provider, user_id)
        if box:
            return box.message(message_id)
        token = self._full_access_token(provider, user_id)
        encoded = quote(message_id, safe="")
        headers = {"Authorization": f"Bearer {token}", "Accept": "application/json"}
        if provider == "gmail":
            data = self._request_json("GET",
                f"https://gmail.googleapis.com/gmail/v1/users/me/messages/{encoded}",
                headers=headers, params={"format": "full"})
            payload = data.get("payload") or {}
            values = self._gmail_headers(payload)
            parts = list(self._gmail_parts(payload))
            plain = [self._decode_gmail_part(p) for p in parts if str(p.get("mimeType", "")).casefold() == "text/plain"]
            markup = [self._decode_gmail_part(p) for p in parts if str(p.get("mimeType", "")).casefold() == "text/html"]
            body_text = next((p for p in plain if p), "")
            if not body_text:
                body_text = next((self._plain_from_html(p) for p in markup if p), "")
            labels = data.get("labelIds", [])
            actual_id = str(data.get("id") or message_id)
            sender = values.get("from", "")[:500]
            return {"id": actual_id[:256], "thread_id": str(data.get("threadId") or "")[:256],
                "sender": sender, "sender_email": parseaddr(sender)[1][:254], "to": values.get("to", "")[:500],
                "cc": values.get("cc", "")[:500], "subject": values.get("subject", "(no subject)")[:500],
                "received_at": values.get("date", "")[:500],
                "is_read": isinstance(labels, list) and "UNREAD" not in labels,
                "body_text": body_text[:50_000], "message_id_header": values.get("message-id", "")[:500],
                "references": values.get("references", "")[:2000],
                "web_link": f"https://mail.google.com/mail/u/0/#all/{quote(actual_id, safe='')}"[:1000]}
        data = self._request_json("GET", f"https://graph.microsoft.com/v1.0/me/messages/{encoded}",
            headers={**headers, "Prefer": 'outlook.body-content-type="text"'},
            params={"$select": "id,conversationId,from,toRecipients,ccRecipients,subject,receivedDateTime,isRead,body,internetMessageId,internetMessageHeaders,webLink"})
        sender = data.get("from")
        from_addr = sender.get("emailAddress", {}) if isinstance(sender, dict) else {}
        if not isinstance(from_addr, dict):
            from_addr = {}
        body = data.get("body")
        body_text = str(body.get("content") or "") if isinstance(body, dict) else ""
        if isinstance(body, dict) and str(body.get("contentType", "")).casefold() == "html":
            body_text = self._plain_from_html(body_text)
        raw_headers = data.get("internetMessageHeaders", [])
        msg_headers = {str(h.get("name", "")).casefold(): str(h.get("value", ""))
                       for h in raw_headers if isinstance(h, dict)} if isinstance(raw_headers, list) else {}
        return {"id": str(data.get("id") or message_id)[:256],
            "thread_id": str(data.get("conversationId") or "")[:256],
            "sender": str(from_addr.get("name") or from_addr.get("address") or "")[:500],
            "sender_email": str(from_addr.get("address") or "")[:254],
            "to": self._graph_address_list(data.get("toRecipients")),
            "cc": self._graph_address_list(data.get("ccRecipients")),
            "subject": str(data.get("subject") or "(no subject)")[:500],
            "received_at": str(data.get("receivedDateTime") or "")[:500],
            "is_read": bool(data.get("isRead", True)), "body_text": body_text[:50_000],
            "message_id_header": str(data.get("internetMessageId") or msg_headers.get("message-id", ""))[:500],
            "references": msg_headers.get("references", "")[:2000], "web_link": str(data.get("webLink") or "")[:1000]}

    def _reply_context(self, provider: str, token: str, message_id: str) -> dict[str, str]:
        encoded = quote(message_id, safe="")
        headers = {"Authorization": f"Bearer {token}", "Accept": "application/json"}
        if provider == "gmail":
            data = self._request_json("GET",
                f"https://gmail.googleapis.com/gmail/v1/users/me/messages/{encoded}", headers=headers,
                params=[("format", "metadata"), ("metadataHeaders", "Message-ID"),
                        ("metadataHeaders", "References"), ("metadataHeaders", "Subject")])
            values = self._gmail_headers(data.get("payload"))
            return {"message_id": values.get("message-id", ""), "references": values.get("references", ""),
                    "thread_id": str(data.get("threadId") or ""), "subject": values.get("subject", "")}
        data = self._request_json("GET", f"https://graph.microsoft.com/v1.0/me/messages/{encoded}",
            headers=headers, params={"$select": "subject,internetMessageId,conversationId,internetMessageHeaders"})
        raw = data.get("internetMessageHeaders", [])
        values = {str(h.get("name", "")).casefold(): str(h.get("value", ""))
                  for h in raw if isinstance(h, dict)} if isinstance(raw, list) else {}
        return {"message_id": str(data.get("internetMessageId") or values.get("message-id", "")),
                "references": values.get("references", ""), "thread_id": str(data.get("conversationId") or ""),
                "subject": str(data.get("subject") or "")}

    @staticmethod
    def _mime_message(to: list[str], cc: list[str], subject: str, body: str,
                      context: dict[str, str] | None = None) -> EmailMessage:
        message = EmailMessage()
        message["To"] = ", ".join(to)
        if cc:
            message["Cc"] = ", ".join(cc)
        if context:
            original_id = MailService._header_value(context.get("message_id", ""), "Message-ID")
            references = MailService._header_value(context.get("references", ""), "References")
            if original_id:
                message["In-Reply-To"] = original_id
                message["References"] = " ".join(part for part in (references, original_id) if part)
        message["Subject"] = subject
        message.set_content(body)
        return message

    def send(self, provider: str, user_id: int, to: list[str], subject: str, body: str,
             cc: list[str] | None = None, reply_to_id: str | None = None) -> dict[str, object]:
        self._check_provider(provider)
        to, cc = self._validate_message_input(to, subject, body, cc)
        if reply_to_id is not None and (not isinstance(reply_to_id, str) or not reply_to_id):
            raise MailAuthorizationError("reply_to_id must be a non-empty message id")
        box = self._imap_box(provider, user_id)
        if box:
            return box.send(to, cc, subject, body, reply_to_id)
        token = self._full_access_token(provider, user_id)
        context = self._reply_context(provider, token, reply_to_id) if reply_to_id else None
        original_subject = self._header_value(context.get("subject", ""), "subject") if context else ""
        effective_subject = self._mail_subject(subject, original_subject)
        self._header_value(effective_subject, "subject")
        if len(effective_subject) > 300:
            raise MailAuthorizationError("subject must be at most 300 characters")
        headers = {"Authorization": f"Bearer {token}", "Accept": "application/json"}
        if provider == "gmail":
            mime = self._mime_message(to, cc, effective_subject, body, context)
            payload = {"raw": base64.urlsafe_b64encode(mime.as_bytes()).rstrip(b"=").decode("ascii")}
            if context and context.get("thread_id"):
                payload["threadId"] = context["thread_id"]
            data = self._request_json("POST", "https://gmail.googleapis.com/gmail/v1/users/me/messages/send",
                headers=headers, json=payload)
            result_id = data.get("id")
            return {"id": result_id if isinstance(result_id, str) else None, "sent": True}
        message = {"subject": effective_subject, "body": {"contentType": "Text", "content": body},
                   "toRecipients": self._graph_recipients(to), "ccRecipients": self._graph_recipients(cc)}
        if reply_to_id:
            draft = self._request_json("POST",
                f"https://graph.microsoft.com/v1.0/me/messages/{quote(reply_to_id, safe='')}/createReply",
                headers=headers, json={})
            draft_id = draft.get("id")
            if not isinstance(draft_id, str):
                raise MailError("Microsoft Graph returned an invalid reply draft")
            root = f"https://graph.microsoft.com/v1.0/me/messages/{quote(draft_id, safe='')}"
            self._request_json("PATCH", root, headers=headers, json=message)
            self._request_json("POST", f"{root}/send", headers=headers, allow_empty=True)
            return {"id": draft_id, "sent": True}
        self._request_json("POST", "https://graph.microsoft.com/v1.0/me/sendMail", headers=headers,
            json={"message": message, "saveToSentItems": True}, allow_empty=True)
        return {"id": None, "sent": True}

    def create_draft(self, provider: str, user_id: int, to: list[str], subject: str, body: str,
                     cc: list[str] | None = None, reply_to_id: str | None = None) -> dict[str, str]:
        self._check_provider(provider)
        to, cc = self._validate_message_input(to, subject, body, cc)
        if reply_to_id is not None and (not isinstance(reply_to_id, str) or not reply_to_id):
            raise MailAuthorizationError("reply_to_id must be a non-empty message id")
        box = self._imap_box(provider, user_id)
        if box:
            return box.create_draft(to, cc, subject, body, reply_to_id)
        token = self._full_access_token(provider, user_id)
        context = self._reply_context(provider, token, reply_to_id) if reply_to_id else None
        original_subject = self._header_value(context.get("subject", ""), "subject") if context else ""
        effective_subject = self._mail_subject(subject, original_subject)
        self._header_value(effective_subject, "subject")
        if len(effective_subject) > 300:
            raise MailAuthorizationError("subject must be at most 300 characters")
        headers = {"Authorization": f"Bearer {token}", "Accept": "application/json"}
        if provider == "gmail":
            mime = self._mime_message(to, cc, effective_subject, body, context)
            payload = {"raw": base64.urlsafe_b64encode(mime.as_bytes()).rstrip(b"=").decode("ascii")}
            if context and context.get("thread_id"):
                payload["threadId"] = context["thread_id"]
            data = self._request_json("POST", "https://gmail.googleapis.com/gmail/v1/users/me/drafts",
                headers=headers, json={"message": payload})
            draft_id = data.get("id")
        else:
            message = {"subject": effective_subject, "body": {"contentType": "Text", "content": body},
                       "toRecipients": self._graph_recipients(to), "ccRecipients": self._graph_recipients(cc)}
            if reply_to_id:
                draft = self._request_json("POST",
                    f"https://graph.microsoft.com/v1.0/me/messages/{quote(reply_to_id, safe='')}/createReply",
                    headers=headers, json={})
                draft_id = draft.get("id")
                if not isinstance(draft_id, str):
                    raise MailError("Microsoft Graph returned an invalid reply draft")
                self._request_json("PATCH", f"https://graph.microsoft.com/v1.0/me/messages/{quote(draft_id, safe='')}",
                    headers=headers, json=message)
            else:
                draft = self._request_json("POST", "https://graph.microsoft.com/v1.0/me/messages",
                    headers=headers, json=message)
                draft_id = draft.get("id")
        if not isinstance(draft_id, str):
            raise MailError("provider returned an invalid draft")
        return {"id": draft_id}

    def modify(self, provider: str, user_id: int, message_id: str, action: str) -> dict[str, bool]:
        self._check_provider(provider)
        allowed = {"mark_read", "mark_unread", "archive", "trash", "star", "unstar", "move_to_inbox"}
        if action not in allowed:
            raise MailAuthorizationError("unsupported mail action")
        box = self._imap_box(provider, user_id)
        if box:
            return box.modify(message_id, action)
        token = self._full_access_token(provider, user_id)
        encoded = quote(message_id, safe="")
        headers = {"Authorization": f"Bearer {token}", "Accept": "application/json"}
        if provider == "gmail":
            root = f"https://gmail.googleapis.com/gmail/v1/users/me/messages/{encoded}"
            if action == "trash":
                self._request_json("POST", f"{root}/trash", headers=headers)
            else:
                add, remove = [], []
                if action == "mark_read": remove = ["UNREAD"]
                elif action == "mark_unread": add = ["UNREAD"]
                elif action == "archive": remove = ["INBOX"]
                elif action == "star": add = ["STARRED"]
                elif action == "unstar": remove = ["STARRED"]
                elif action == "move_to_inbox": add = ["INBOX"]
                self._request_json("POST", f"{root}/modify", headers=headers,
                    json={"addLabelIds": add, "removeLabelIds": remove})
            return {"ok": True}
        root = f"https://graph.microsoft.com/v1.0/me/messages/{encoded}"
        if action == "mark_read":
            self._request_json("PATCH", root, headers=headers, json={"isRead": True}, allow_empty=True)
        elif action == "mark_unread":
            self._request_json("PATCH", root, headers=headers, json={"isRead": False}, allow_empty=True)
        elif action == "star":
            self._request_json("PATCH", root, headers=headers, json={"flag": {"flagStatus": "flagged"}}, allow_empty=True)
        elif action == "unstar":
            self._request_json("PATCH", root, headers=headers, json={"flag": {"flagStatus": "notFlagged"}}, allow_empty=True)
        else:
            destination = {"archive": "archive", "trash": "deleteditems", "move_to_inbox": "inbox"}[action]
            self._request_json("POST", f"{root}/move", headers=headers, json={"destinationId": destination})
        return {"ok": True}

    def inbox(self, provider: str, user_id: int, limit: int = 20) -> list[dict[str, object]]:
        self._check_provider(provider)
        if not 1 <= limit <= MAX_MESSAGES:
            raise MailAuthorizationError(f"limit must be between 1 and {MAX_MESSAGES}")
        if provider == "imap" or self._imap_box(provider, user_id):
            rows = self.messages(provider, user_id, "inbox", "", limit)["messages"]
            return [{"provider": provider, "id": r["id"], "sender": r["sender"], "subject": r["subject"],
                     "received_at": r["received_at"], "is_read": r["is_read"]} for r in rows]
        token = self._access_token(provider, user_id)
        if provider == "gmail":
            return self._gmail_inbox(token, limit)
        return self._microsoft_inbox(token, limit)

    def _take_pending(self, provider: str, state: str) -> PendingAuthorization:
        if not state:
            raise MailAuthorizationError("missing OAuth state")
        with self._lock:
            pending = self._pending.pop(state, None)
        if not pending or pending.provider != provider or pending.expires_at <= time.time():
            raise MailAuthorizationError("OAuth state is invalid, expired, or already used")
        return pending

    @staticmethod
    def _request_json(method: str, url: str, *, allow_empty: bool = False, **kwargs: object) -> dict:
        try:
            response = httpx.request(method, url, timeout=REQUEST_TIMEOUT, **kwargs)
            response.raise_for_status()
        except httpx.HTTPStatusError as exc:
            status = exc.response.status_code
            if status == 401:
                raise MailAuthorizationError("provider rejected authorization; reconnect the mailbox") from exc
            if status == 400:
                try:
                    error_data = exc.response.json()
                except ValueError:
                    error_data = {}
                if isinstance(error_data, dict) and error_data.get("error") == "invalid_grant" and "token" in url:
                    raise MailAuthorizationError("mailbox authorization expired or was revoked; reconnect the mailbox") from exc
            if status == 429:
                raise MailError("provider rate limit reached; retry later") from exc
            raise MailError(f"provider request failed with HTTP {status}") from exc
        except httpx.RequestError as exc:
            raise MailError("provider request failed; check connectivity and try again") from exc
        if allow_empty and response.status_code in (202, 204) and not response.content:
            return {}
        try:
            data = response.json()
        except ValueError as exc:
            raise MailError("provider returned an invalid response") from exc
        if not isinstance(data, dict):
            raise MailError("provider returned an invalid response")
        return data

    @staticmethod
    def _validated_token(provider: str, response: dict, access: str = "metadata") -> dict[str, object]:
        if access not in ("metadata", "full"):
            raise MailAuthorizationError("access must be metadata or full")
        access_token, expires_in = response.get("access_token"), response.get("expires_in")
        scope = str(response.get("scope") or "")
        if not isinstance(access_token, str) or not access_token or not isinstance(expires_in, (int, float)):
            raise MailError("provider returned an incomplete OAuth token")
        if not math.isfinite(float(expires_in)):
            raise MailError("provider returned an invalid token lifetime")
        def scope_key(value: str) -> str:
            return value.casefold().rstrip("/").rsplit("/", 1)[-1]
        granted = {scope_key(value) for value in scope.split()}
        if provider == "gmail":
            required = {"gmail.modify" if access == "full" else "gmail.metadata"}
            forbidden = set() if access == "full" else {"gmail.send", "gmail.modify", "gmail.readonly", "mail.google.com"}
        elif provider == "microsoft":
            required = {"mail.readwrite", "mail.send"} if access == "full" else {"mail.readbasic"}
            forbidden = set() if access == "full" else {"mail.read", "mail.readwrite", "mail.send"}
        else:
            raise MailAuthorizationError("unsupported mail provider")
        if not required.issubset(granted):
            mode = "full-access" if access == "full" else "metadata-only"
            raise MailAuthorizationError(f"provider did not grant the required {mode} permission")
        if granted.intersection(forbidden):
            raise MailAuthorizationError("provider granted broader mailbox permissions than this read-only feature allows")
        refresh_token = response.get("refresh_token")
        if refresh_token is not None and not isinstance(refresh_token, str):
            raise MailError("provider returned an invalid refresh token")
        return {"access_token": access_token, "refresh_token": refresh_token, "scope": scope,
                "access": access, "expires_at": time.time() + max(0, float(expires_in))}

    def _access_token(self, provider: str, user_id: int) -> str:
        name = self._credential_name(provider, user_id)
        raw = self.vault.get(name)
        if raw is None:
            raise MailNotConnected(f"{provider} mailbox is not connected")
        try:
            token = json.loads(raw)
        except (TypeError, ValueError) as exc:
            raise MailError("stored provider authorization is invalid; disconnect and reconnect") from exc
        if not isinstance(token, dict) or not isinstance(token.get("access_token"), str):
            raise MailError("stored provider authorization is invalid; disconnect and reconnect")
        expires_at = token.get("expires_at", 0)
        if not isinstance(expires_at, (int, float)) or not math.isfinite(float(expires_at)):
            raise MailError("stored provider authorization is invalid; disconnect and reconnect")
        if expires_at > time.time() + 60:
            return token["access_token"]
        refresh_token = token.get("refresh_token")
        if not isinstance(refresh_token, str) or not refresh_token:
            raise MailAuthorizationError(f"{provider} authorization expired; reconnect the mailbox")

        access = token.get("access", "metadata")
        if access not in ("metadata", "full"):
            raise MailError("stored provider authorization is invalid; disconnect and reconnect")
        details = self._provider(provider, access)
        payload = {
            "client_id": self.client_ids[provider],
            "grant_type": "refresh_token",
            "refresh_token": refresh_token,
        }
        if provider == "microsoft":
            payload["scope"] = details["scope"]
        secret = self.vault.get(f"mail:client_secret:{provider}") if provider == "gmail" else None
        if secret:
            payload["client_secret"] = secret
        try:
            response = self._request_json("POST", details["token_url"], data=payload)
        except MailAuthorizationError as exc:
            if "invalid_grant" in str(exc) or "expired or was revoked" in str(exc):
                token["needs_reconnect"] = True
                self.vault.put(name, provider, json.dumps(token, separators=(",", ":")), "mail-token-refresh")
            raise
        response.setdefault("scope", token.get("scope", ""))
        updated = self._validated_token(provider, response, access)
        if not updated.get("refresh_token"):
            updated["refresh_token"] = refresh_token
        self.vault.put(name, provider, json.dumps(updated, separators=(",", ":")), "mail-token-refresh")
        return str(updated["access_token"])

    def _gmail_inbox(self, access_token: str, limit: int) -> list[dict[str, object]]:
        headers = {"Authorization": f"Bearer {access_token}", "Accept": "application/json"}
        data = self._request_json(
            "GET",
            "https://gmail.googleapis.com/gmail/v1/users/me/messages",
            headers=headers,
            params={"labelIds": "INBOX", "maxResults": limit},
        )
        messages = data.get("messages", [])
        if not isinstance(messages, list):
            raise MailError("Gmail returned an invalid message list")
        result = []
        for item in messages[:limit]:
            if not isinstance(item, dict) or not isinstance(item.get("id"), str):
                raise MailError("Gmail returned an invalid message reference")
            detail = self._request_json(
                "GET",
                f"https://gmail.googleapis.com/gmail/v1/users/me/messages/{quote(item['id'], safe='')}",
                headers=headers,
                params=[
                    ("format", "metadata"),
                    ("metadataHeaders", "From"),
                    ("metadataHeaders", "Subject"),
                    ("metadataHeaders", "Date"),
                ],
            )
            payload = detail.get("payload") or {}
            raw_headers = payload.get("headers", []) if isinstance(payload, dict) else []
            if not isinstance(raw_headers, list):
                raise MailError("Gmail returned invalid message metadata")
            headers_by_name = {
                str(header.get("name", "")).casefold(): str(header.get("value", ""))[:500]
                for header in raw_headers if isinstance(header, dict)
            }
            labels = detail.get("labelIds", [])
            sender = headers_by_name.get("from", "")
            result.append({
                "provider": "gmail",
                "id": item["id"][:256],
                "sender": sender,
                "sender_email": parseaddr(sender)[1][:254],
                "subject": headers_by_name.get("subject", "(no subject)"),
                "received_at": headers_by_name.get("date", ""),
                "is_read": isinstance(labels, list) and "UNREAD" not in labels,
            })
        return result

    def _microsoft_inbox(self, access_token: str, limit: int) -> list[dict[str, object]]:
        data = self._request_json(
            "GET",
            "https://graph.microsoft.com/v1.0/me/mailFolders/inbox/messages",
            headers={"Authorization": f"Bearer {access_token}", "Accept": "application/json"},
            params={
                "$top": limit,
                "$select": "id,subject,from,receivedDateTime,isRead",
                "$orderby": "receivedDateTime desc",
            },
        )
        messages = data.get("value")
        if not isinstance(messages, list):
            raise MailError("Microsoft Graph returned an invalid message list")
        result = []
        for item in messages[:limit]:
            if not isinstance(item, dict) or not isinstance(item.get("id"), str):
                raise MailError("Microsoft Graph returned an invalid message")
            sender = item.get("from")
            address = sender.get("emailAddress", {}) if isinstance(sender, dict) else {}
            if not isinstance(address, dict):
                address = {}
            result.append({
                "provider": "microsoft",
                "id": item["id"][:256],
                "sender": str(address.get("name") or address.get("address") or "")[:500],
                "sender_email": str(address.get("address") or "")[:254],
                "subject": str(item.get("subject") or "(no subject)")[:500],
                "received_at": str(item.get("receivedDateTime") or "")[:100],
                "is_read": bool(item.get("isRead", True)),
            })
        return result
