from __future__ import annotations

import hashlib
import hmac
import json
import re
import secrets
import xml.etree.ElementTree as ET
from datetime import datetime, timezone
from typing import Any
from urllib.parse import parse_qsl, quote, unquote, urlencode, urlsplit

import httpx

from .db import Database
from .security import Vault
from .util import now_iso

AWS_ALGORITHM = "AWS4-HMAC-SHA256"
VAULT_NAMES = {
    "r2": ("cloud:r2_access_key_id", "cloud:r2_secret_access_key"),
    "resend": ("cloud:resend_api_key",),
    "sentry": ("cloud:sentry_dsn",),
    "supabase": ("cloud:supabase_anon_key",),
    "supabase_storage": ("cloud:supabase_s3_access_key_id", "cloud:supabase_s3_secret_access_key"),
}
PROVIDERS: dict[str, dict[str, Any]] = {
    "supabase_storage": {"name": "Supabase Storage", "kind": "Storage", "purpose": "Optional remote copy of local database backups via Supabase's S3-compatible API; no card needed on the free plan.",
                         "classification": "B", "allowance": "Free plan lists 1 GB file storage and 5 GB egress; a per-file size limit applies (about 50 MB; verify). Projects pause after one week of inactivity.",
                         "pricing_url": "https://supabase.com/pricing", "card": "Free plan is listed; card requirement not verified for this workspace.",
                         "overage": "Free plan caps apply; paid upgrades/add-ons can incur charges. Uploads fail if the project is paused.",
                         "fields": ["endpoint", "region", "bucket", "access_key_id", "secret_access_key"], "public_fields": ["endpoint", "region", "bucket"],
                         "credential_fields": ["access_key_id", "secret_access_key"]},
    "r2": {"name": "Cloudflare R2", "kind": "Storage", "purpose": "Optional remote copy of local database backups; server-side object operations.",
           "classification": "B", "allowance": "Standard storage: 10 GB-month, 1 million Class A operations, 10 million Class B operations per month; internet egress is free. Infrequent Access has separate pricing.",
           "pricing_url": "https://developers.cloudflare.com/r2/pricing/", "card": "A billing account/subscription may be required; verify in Cloudflare dashboard.",
           "overage": "Usage beyond included Standard allowances is billed at published rates; monitor storage and operations.",
           "fields": ["account_id", "bucket", "access_key_id", "secret_access_key"], "public_fields": ["account_id", "bucket"],
           "credential_fields": ["access_key_id", "secret_access_key"]},
    "resend": {"name": "Resend", "kind": "Email", "purpose": "Administrator-triggered test email only; no system email workflow is currently wired.",
               "classification": "B", "allowance": "Free plan lists 3,000 emails per month; check the current daily/domain limits in the dashboard.",
               "pricing_url": "https://resend.com/pricing", "card": "Free plan is listed; card requirement not verified for this workspace.",
               "overage": "Over-quota sending is blocked on the free plan unless a paid plan/overage setting is enabled; verify current account behavior.",
               "fields": ["api_key", "from_address"], "public_fields": ["from_address"], "credential_fields": ["api_key"]},
    "sentry": {"name": "Sentry", "kind": "Monitoring", "purpose": "Best-effort sanitized FastAPI exception events; health check sends nothing.",
               "classification": "B", "allowance": "Developer free plan lists 5,000 errors and 5 million spans; other event categories have separate quotas. Verify current project limits.",
               "pricing_url": "https://sentry.io/pricing/", "card": "Free plan is listed; card requirement not verified for this workspace.",
               "overage": "Events over quota may be rejected/dropped; paid quota increases or upgrades can incur charges. Verify the current project quota settings.",
               "fields": ["dsn"], "public_fields": [], "credential_fields": ["dsn"]},
    "supabase": {"name": "Supabase", "kind": "Database-check", "purpose": "Connectivity/REST health check only; no backup target or Postgres migration is implemented.",
                 "classification": "B", "allowance": "Free plan lists 500 MB database, 5 GB egress, 5 GB cached egress, 1 GB file storage, and up to 2 active projects; projects pause after one week of inactivity.",
                 "pricing_url": "https://supabase.com/pricing", "card": "Free plan is listed; card requirement not verified for this workspace.",
                 "overage": "Free plan projects pause after one week of inactivity; usage caps apply. Paid plan upgrades/add-ons can incur charges. No Postgres migration or data transfer is implemented.",
                 "fields": ["project_url", "anon_key"], "public_fields": ["project_url"], "credential_fields": ["anon_key"]},
}


def _signing_key(secret: str, date: str, region: str, service: str) -> bytes:
    def sign(key: bytes, value: str) -> bytes:
        return hmac.new(key, value.encode("utf-8"), hashlib.sha256).digest()
    date_key = sign(("AWS4" + secret).encode("utf-8"), date)
    return sign(sign(sign(date_key, region), service), "aws4_request")


def sign_v4(method: str, url: str, headers: dict[str, str], payload: bytes, access_key: str,
            secret_key: str, region: str = "auto", service: str = "s3", now: datetime | None = None) -> dict[str, str]:
    """Return SigV4 headers for a request; exposed for deterministic AWS test-vector checks."""
    now = now or datetime.now(timezone.utc)
    amz_date = now.astimezone(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    day = amz_date[:8]
    parts = urlsplit(url)
    normalized = {k.lower().strip(): " ".join(str(v).strip().split()) for k, v in headers.items()}
    normalized["host"] = parts.netloc
    normalized["x-amz-date"] = amz_date
    payload_hash = hashlib.sha256(payload).hexdigest()
    if service == "s3":
        normalized["x-amz-content-sha256"] = payload_hash
    signed_names = sorted(normalized)
    canonical_headers = "".join(f"{key}:{normalized[key]}\n" for key in signed_names)
    query_pairs = sorted((quote(key, safe="-_.~"), quote(value, safe="-_.~"))
                         for key, value in parse_qsl(parts.query, keep_blank_values=True))
    canonical_query = "&".join(f"{key}={value}" for key, value in query_pairs)
    canonical = "\n".join((method.upper(), quote(unquote(parts.path or "/"), safe="/-_.~"), canonical_query,
                            canonical_headers, ";".join(signed_names), payload_hash))
    scope = f"{day}/{region}/{service}/aws4_request"
    string_to_sign = "\n".join((AWS_ALGORITHM, amz_date, scope, hashlib.sha256(canonical.encode()).hexdigest()))
    signature = hmac.new(_signing_key(secret_key, day, region, service), string_to_sign.encode(), hashlib.sha256).hexdigest()
    generated = {"host": parts.netloc, "x-amz-date": amz_date}
    if service == "s3":
        generated["x-amz-content-sha256"] = normalized["x-amz-content-sha256"]
    return {**{k: v for k, v in headers.items()}, **generated,
            "Authorization": f"{AWS_ALGORITHM} Credential={access_key}/{scope}, SignedHeaders={';'.join(signed_names)}, Signature={signature}"}


def scrub_sentry_text(value: str) -> str:
    value = str(value or "")[:2000]
    value = re.sub(r"(?i)bearer\s+\S+", "Bearer [redacted]", value)
    value = re.sub(r"(?i)(api[_-]?key|token|secret|password|authorization)(\s*[=:]\s*)[^\s,;]+", r"\1\2[redacted]", value)
    value = re.sub(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}", "[email]", value)
    value = re.sub(r"\b(?:\d{1,3}\.){3}\d{1,3}\b", "[ip]", value)
    value = re.sub(r"\b(?:\+?\d[\d ().-]{7,}\d)\b", "[phone]", value)
    value = re.sub(r"https?://[^\s]+", "[url]", value)
    return value[:1000]


class CloudRegistry:
    """Optional cloud providers. Configuration metadata is local; credentials live only in Vault."""
    def __init__(self, db: Database, vault: Vault, client_factory=httpx.Client, timeout: float = 8.0) -> None:
        self.db, self.vault, self.client_factory, self.timeout = db, vault, client_factory, timeout
        self._config()

    def _config(self) -> dict[str, dict[str, Any]]:
        row = self.db.one("SELECT value FROM settings WHERE key='cloud.providers'")
        try:
            values = json.loads(row["value"]) if row else {}
        except (ValueError, TypeError):
            values = {}
        if not isinstance(values, dict):
            values = {}
        normalized = {}
        for name in PROVIDERS:
            entry = values.get(name)
            if not isinstance(entry, dict):
                entry = {}
            normalized[name] = {**entry, "enabled": bool(entry.get("enabled", False))}
        if row is None:
            self.db.execute("INSERT INTO settings (key,value,updated_at,updated_by) VALUES (?,?,?,?)",
                            ("cloud.providers", json.dumps(normalized), now_iso(), "system"))
        return normalized

    def _save_config(self, values: dict[str, dict[str, Any]], actor: str) -> None:
        self.db.execute("INSERT INTO settings (key,value,updated_at,updated_by) VALUES (?,?,?,?) "
                        "ON CONFLICT(key) DO UPDATE SET value=excluded.value,updated_at=excluded.updated_at,updated_by=excluded.updated_by",
                        ("cloud.providers", json.dumps(values), now_iso(), actor))

    def killed(self) -> bool:
        row = self.db.one("SELECT value FROM settings WHERE key='cloud.kill_switch'")
        return bool(row and row["value"] == "1")

    def public_status(self) -> dict[str, Any]:
        configs = self._config()
        result = {}
        for name, meta in PROVIDERS.items():
            state = self.db.one("SELECT last_health_at,last_health_ok,last_health_reason FROM cloud_provider_state WHERE provider=?", (name,)) or {}
            configured = all(bool(configs[name].get(k)) for k in meta["public_fields"]) and all(
                bool(self.vault.get(vault_name)) for vault_name in VAULT_NAMES[name])
            if name == "sentry":
                configured = configured and _parse_sentry_dsn(self.vault.get(VAULT_NAMES[name][0])) is not None
            entry = {key: meta[key] for key in ("name", "kind", "purpose", "classification", "allowance", "pricing_url", "card", "overage")}
            result[name] = {**entry, "configuration": {key: configs[name].get(key, "") for key in meta["public_fields"]},
                            "configured": configured,
                            "enabled": bool(configs[name].get("enabled")) and configured and not self.killed(),
                            "last_health_at": state.get("last_health_at"),
                            "last_health_ok": None if state.get("last_health_ok") is None else bool(state["last_health_ok"]),
                            "last_health_reason": state.get("last_health_reason"),
                            "verification_note": "Verify manually; last checked: not verified",
                            "usage": "manual quota verification required"}
        return {"providers": result, "kill_switch": self.killed(), "postgres_note": "Supabase/Postgres migration is not implemented."}

    def configure(self, name: str, fields: dict[str, Any], actor: str) -> dict[str, Any]:
        if name not in PROVIDERS:
            raise ValueError("unknown provider")
        meta = PROVIDERS[name]
        configs = self._config()
        clean = {}
        for field in meta["public_fields"]:
            value = str(fields.get(field, configs[name].get(field, "")) or "").strip()[:500]
            if field == "project_url":
                parsed = urlsplit(value)
                host = (parsed.hostname or "").lower()
                if (parsed.scheme != "https" or not host.endswith(".supabase.co") or parsed.username or parsed.password
                        or parsed.path not in ("", "/") or parsed.query or parsed.fragment):
                    raise ValueError("project_url must be an https Supabase project URL without path or credentials")
                value = value.rstrip("/")
            if field == "endpoint":
                parsed = urlsplit(value)
                host = (parsed.hostname or "").lower()
                if (parsed.scheme != "https" or not (host.endswith(".supabase.co") or host.endswith(".supabase.com")) or parsed.username
                        or parsed.password or parsed.query or parsed.fragment):
                    raise ValueError("endpoint must be the https Supabase S3 endpoint, e.g. https://<ref>.storage.supabase.co/storage/v1/s3")
                value = value.rstrip("/")
            if field == "region" and value and not re.fullmatch(r"[a-z0-9-]{2,32}", value):
                raise ValueError("region must look like us-east-1")
            if field == "account_id" and value and not re.fullmatch(r"[a-fA-F0-9]{32}", value):
                raise ValueError("account_id must be a 32-character Cloudflare account id")
            if field == "bucket" and value and not re.fullmatch(r"[a-z0-9][a-z0-9-]{1,61}[a-z0-9]", value):
                raise ValueError("bucket must be a 3-63 character lowercase R2 bucket name")
            clean[field] = value
        if name == "resend":
            address = str(fields.get("from_address", configs[name].get("from_address", "")) or "").strip()[:254]
            if address and not re.fullmatch(r"[^\s@]+@[^\s@]+\.[^\s@]+", address):
                raise ValueError("from_address must be an email address")
            clean["from_address"] = address
        for field, vault_name in zip(meta["credential_fields"], VAULT_NAMES[name]):
            value = str(fields.get(field) or "").strip()[:4000]
            if value:
                self.vault.put(vault_name, name, value, actor)
        configs[name].update(clean)
        self._save_config(configs, actor)
        return self.public_status()["providers"][name]

    def enable(self, name: str, enabled: bool, actor: str) -> dict[str, Any]:
        if name not in PROVIDERS:
            raise ValueError("unknown provider")
        configs = self._config()
        if enabled and self.killed():
            raise ValueError("global cloud kill switch is active")
        if enabled and not self.public_status()["providers"][name]["configured"]:
            raise ValueError("save all required provider settings before enabling")
        configs[name]["enabled"] = bool(enabled)
        self._save_config(configs, actor)
        return self.public_status()["providers"][name]

    def kill_switch(self, actor: str, enabled: bool = True) -> None:
        value = "1" if enabled else "0"
        self.db.execute("INSERT INTO settings (key,value,updated_at,updated_by) VALUES ('cloud.kill_switch',?,?,?) "
                        "ON CONFLICT(key) DO UPDATE SET value=excluded.value,updated_at=excluded.updated_at,updated_by=excluded.updated_by",
                        (value, now_iso(), actor))
        if enabled:
            configs = self._config()
            for config in configs.values():
                config["enabled"] = False
            self._save_config(configs, actor)

    def _record_health(self, name: str, ok: bool, reason: str | None) -> None:
        self.db.execute("INSERT INTO cloud_provider_state (provider,last_health_at,last_health_ok,last_health_reason) VALUES (?,?,?,?) "
                        "ON CONFLICT(provider) DO UPDATE SET last_health_at=excluded.last_health_at,last_health_ok=excluded.last_health_ok,last_health_reason=excluded.last_health_reason",
                        (name, now_iso(), int(ok), (reason or "")[:240]))

    def is_enabled(self, name: str) -> bool:
        return bool(self.public_status()["providers"].get(name, {}).get("enabled"))

    def supabase_login(self, email: str, password: str) -> str | None:
        return self.supabase_login_check(email, password)[0]

    def supabase_login_check(self, email: str, password: str) -> tuple[str | None, str]:
        """Verify credentials with Supabase Auth; return (confirmed email, reason when refused)."""
        if not self.is_enabled("supabase"):
            return None, "Supabase is not enabled on the Cloud page"
        base = self._config()["supabase"].get("project_url", "").rstrip("/")
        key = self.vault.get(VAULT_NAMES["supabase"][0])
        if not base or not key:
            return None, "Supabase URL or anon key is not saved"
        if not email or not password:
            return None, "enter the Supabase email and password"
        try:
            with self.client_factory(timeout=self.timeout) as client:
                response = client.post(base + "/auth/v1/token", params={"grant_type": "password"},
                                       headers={"apikey": key}, json={"email": email.strip(), "password": password})
        except httpx.HTTPError as exc:
            return None, f"cannot reach Supabase ({type(exc).__name__}); the project may be paused"
        if response.status_code >= 500:
            return None, f"Supabase returned HTTP {response.status_code}; the project may be paused"
        if response.status_code != 200:
            try:
                code = str(response.json().get("error_code") or response.json().get("msg") or "")[:80]
            except ValueError:
                code = ""
            hint = {"invalid_credentials": "wrong email or password (use the Supabase user's password, not your local one)",
                    "email_not_confirmed": "email not confirmed yet; open the confirmation email from Supabase and click its link, then sign in (check spam)",
                    "invalid_api_key": "the anon key is wrong"}.get(code, code or f"HTTP {response.status_code}")
            if response.status_code in (401, 403) and not code:
                hint = "the anon key was rejected"
            return None, f"Supabase refused the login: {hint}"
        user = response.json().get("user") or {}
        if not user.get("email_confirmed_at") or not user.get("email"):
            return None, "email not confirmed in Supabase"
        return str(user["email"]).strip().lower(), ""

    def supabase_signup(self, email: str, password: str) -> str:
        """Create a Supabase Auth user; returns a message for the user. Supabase sends its own confirmation email."""
        if not self.is_enabled("supabase"):
            raise ValueError("Supabase sign-in is not enabled")
        base = self._config()["supabase"].get("project_url", "").rstrip("/")
        key = self.vault.get(VAULT_NAMES["supabase"][0])
        email = email.strip()
        if not base or not key:
            raise ValueError("Supabase URL or anon key is not saved")
        if not re.fullmatch(r"[^@\s]{1,64}@[^@\s]{1,255}\.[^@\s]{2,}", email) or len(password) < 8:
            raise ValueError("enter a valid email and a password of at least 8 characters")
        try:
            with self.client_factory(timeout=self.timeout) as client:
                response = client.post(base + "/auth/v1/signup", headers={"apikey": key}, json={"email": email, "password": password})
        except httpx.HTTPError as exc:
            raise ValueError(f"cannot reach Supabase ({type(exc).__name__}); the project may be paused")
        if response.status_code >= 400:
            try:
                msg = str(response.json().get("msg") or response.json().get("error_description") or "")[:140]
            except ValueError:
                msg = ""
            raise ValueError(f"Supabase refused the sign-up: {msg or 'HTTP ' + str(response.status_code)}")
        return "Account created. Check your email and click the confirmation link, then sign in."

    def supabase_access(self) -> dict[str, Any]:
        row = self.db.one("SELECT value FROM settings WHERE key='auth.supabase_access'")
        try:
            data = json.loads(row["value"]) if row else {}
        except (ValueError, TypeError):
            data = {}
        return {"self_signup": bool(data.get("self_signup", True)),
                "admin_emails": [e for e in data.get("admin_emails", []) if isinstance(e, str)]}

    def set_supabase_access(self, self_signup: bool, admin_emails: list[str], actor: str) -> dict[str, Any]:
        emails = sorted({e.strip().lower() for e in admin_emails if "@" in e and len(e) < 255})
        self.db.execute("INSERT INTO settings (key,value,updated_at,updated_by) VALUES ('auth.supabase_access',?,?,?) "
                        "ON CONFLICT(key) DO UPDATE SET value=excluded.value,updated_at=excluded.updated_at,updated_by=excluded.updated_by",
                        (json.dumps({"self_signup": bool(self_signup), "admin_emails": emails}), now_iso(), actor))
        return self.supabase_access()

    def health(self, name: str, send_test_event: bool = False) -> dict[str, Any]:
        if name not in PROVIDERS:
            raise ValueError("unknown provider")
        try:
            resend_note = None
            config = self._config()[name]
            if name == "r2":
                self._r2_request("GET", "", query={"list-type": "2", "max-keys": "1"}, allow_disabled=True, provider="r2")
            elif name == "supabase_storage":
                self._r2_request("GET", "", query={"list-type": "2", "max-keys": "1"}, allow_disabled=True, provider="supabase_storage")
            elif name == "resend":
                key = self.vault.get(VAULT_NAMES[name][0])
                if not key:
                    raise ValueError("provider is not configured")
                with self.client_factory(timeout=self.timeout) as client:
                    response = client.get("https://api.resend.com/domains", headers={"Authorization": f"Bearer {key}"})
                if response.status_code >= 400:
                    restricted = response.status_code in (401, 403) and "restricted_api_key" in response.text
                    if not restricted:
                        raise RuntimeError(f"provider returned HTTP {response.status_code}")
                    resend_note = "key accepted (sending-only access); use Send test email to confirm delivery"
            elif name == "sentry":
                dsn = self.vault.get(VAULT_NAMES[name][0])
                if not _parse_sentry_dsn(dsn):
                    raise ValueError("DSN shape is invalid")
                if send_test_event:
                    if not self.is_enabled(name):
                        raise ValueError("enable Sentry before sending a test event")
                    if not self._send_sentry("Test event from CareerOS", "CloudTestEvent", send_test_event=True):
                        raise RuntimeError("Sentry rejected the test event")
            elif name == "supabase":
                base, key = config.get("project_url", ""), self.vault.get(VAULT_NAMES[name][0])
                if not base or not key:
                    raise ValueError("provider is not configured")
                with self.client_factory(timeout=self.timeout) as client:
                    response = client.get(base + "/auth/v1/health", headers={"apikey": key})
                if response.status_code >= 500:
                    raise RuntimeError(f"HTTP {response.status_code}: project may be paused; restore it in the Supabase dashboard")
                if response.status_code >= 400:
                    raise RuntimeError(f"provider returned HTTP {response.status_code}")
            reason = "DSN shape valid; no event sent" if name == "sentry" and not send_test_event else resend_note
            self._record_health(name, True, reason)
            return {"ok": True, "checked_at": now_iso(), "reason": reason}
        except Exception as exc:
            reason = str(exc)[:240] if isinstance(exc, (ValueError, RuntimeError)) else f"request failed ({type(exc).__name__})"
            if name == "sentry" and "DSN" not in reason:
                reason = f"request failed ({type(exc).__name__})"
            self._record_health(name, False, reason)
            return {"ok": False, "checked_at": now_iso(), "reason": reason}

    def active_store(self) -> str | None:
        for name in ("r2", "supabase_storage"):
            if self.is_enabled(name):
                return name
        return None

    def _r2_request(self, method: str, key: str, body: bytes = b"", query: dict[str, str] | None = None,
                    allow_disabled: bool = False, provider: str | None = None) -> httpx.Response:
        provider = provider or self.active_store() or "r2"
        label = PROVIDERS[provider]["name"]
        if not allow_disabled and not self.is_enabled(provider):
            raise RuntimeError(f"{label} is disabled; using local storage")
        config = self._config()[provider]
        access, secret = (self.vault.get(v) for v in VAULT_NAMES[provider])
        if not config.get("bucket") or not access or not secret:
            raise ValueError(f"{label} is not configured")
        if provider == "r2":
            if not config.get("account_id"):
                raise ValueError(f"{label} is not configured")
            endpoint, region = f"https://{config['account_id']}.r2.cloudflarestorage.com", "auto"
        else:
            if not config.get("endpoint"):
                raise ValueError(f"{label} is not configured")
            endpoint, region = config["endpoint"], config.get("region") or "us-east-1"
        object_path = "/" + quote(config["bucket"], safe="-_.~") + ("/" + quote(key, safe="/-_.~") if key else "")
        query_text = urlencode(sorted((query or {}).items()))
        url = endpoint + object_path + ("?" + query_text if query_text else "")
        headers = sign_v4(method, url, {}, body, access, secret, region=region, service="s3")
        with self.client_factory(timeout=self.timeout) as client:
            response = client.request(method, url, content=body if method in ("PUT", "POST") else None, headers=headers)
        if response.status_code >= 400:
            raise RuntimeError(f"{label} returned HTTP {response.status_code}")
        return response

    def put_object(self, key: str, body: bytes) -> dict[str, Any]:
        if not key or key.startswith("/") or ".." in key.split("/"):
            raise ValueError("invalid object key")
        self._r2_request("PUT", key, body)
        return {"ok": True, "key": key, "bytes": len(body)}

    def get_object(self, key: str) -> bytes:
        if not key or key.startswith("/") or ".." in key.split("/"):
            raise ValueError("invalid object key")
        return self._r2_request("GET", key).content

    def list_objects(self, limit: int = 100) -> list[str]:
        limit = min(max(int(limit), 1), 1000)
        response = self._r2_request("GET", "", query={"list-type": "2", "max-keys": str(limit)})
        root = ET.fromstring(response.content)
        return [item.text or "" for item in root.findall(".//{*}Key")][:limit]

    def delete_object(self, key: str) -> bool:
        if not key or key.startswith("/") or ".." in key.split("/"):
            raise ValueError("invalid object key")
        self._r2_request("DELETE", key)
        return True

    def send_email(self, to_address: str, subject: str, text: str) -> dict[str, Any]:
        if not self.is_enabled("resend"):
            raise RuntimeError("Resend is disabled; email was not sent")
        config, key = self._config()["resend"], self.vault.get(VAULT_NAMES["resend"][0])
        if not config.get("from_address") or not key:
            raise ValueError("Resend is not configured")
        payload = {"from": config["from_address"], "to": [to_address], "subject": subject[:200], "text": text[:4000]}
        with self.client_factory(timeout=self.timeout) as client:
            response = client.post("https://api.resend.com/emails", headers={"Authorization": f"Bearer {key}"}, json=payload)
        if response.status_code >= 400:
            raise RuntimeError(f"Resend returned HTTP {response.status_code}")
        try:
            data = response.json()
        except ValueError:
            data = {}
        return {"ok": True, "provider_id": data.get("id") if isinstance(data, dict) else None}

    def _send_sentry(self, message: str, exception_type: str, send_test_event: bool = False) -> bool:
        dsn = self.vault.get(VAULT_NAMES["sentry"][0])
        parsed = _parse_sentry_dsn(dsn)
        if not parsed:
            return False
        public_key, host, project = parsed
        event_id = secrets.token_hex(16)
        event = {"event_id": event_id, "timestamp": datetime.now(timezone.utc).isoformat(), "platform": "python",
                 "level": "error", "logger": "careeros", "message": scrub_sentry_text(message),
                 "exception": {"values": [{"type": scrub_sentry_text(exception_type), "value": scrub_sentry_text(message)}]},
                 "tags": {"source": "careeros-test" if send_test_event else "careeros"}}
        envelope = (json.dumps({"event_id": event_id, "sent_at": datetime.now(timezone.utc).isoformat()}, separators=(",", ":")) + "\n"
                    + '{"type":"event"}\n' + json.dumps(event, separators=(",", ":")) + "\n")
        url = f"https://{host}/api/{quote(project, safe='')}/envelope/"
        with self.client_factory(timeout=self.timeout) as client:
            response = client.post(url, params={"sentry_key": public_key, "sentry_version": "7"},
                                   content=envelope, headers={"Content-Type": "application/x-sentry-envelope"})
        return response.status_code < 400

    def capture_exception(self, exc: Exception) -> None:
        try:
            if self.is_enabled("sentry"):
                self._send_sentry("Unhandled server exception", type(exc).__name__)
        except Exception:
            return


def _parse_sentry_dsn(dsn: str | None) -> tuple[str, str, str] | None:
    if not dsn:
        return None
    try:
        parts = urlsplit(dsn.strip())
        project = parts.path.strip("/").split("/")[-1]
        if parts.scheme != "https" or not parts.hostname or not parts.username or parts.password or not re.fullmatch(r"[A-Za-z0-9_-]+", project):
            return None
        host = parts.hostname + (f":{parts.port}" if parts.port else "")
        prefix = "/".join(parts.path.strip("/").split("/")[:-1])
        if prefix:
            host += "/" + quote(prefix, safe="/-_.~")
        return parts.username, host, project
    except (ValueError, AttributeError):
        return None


def backup_created(db: Database, vault: Vault, path, actor: str = "cli") -> dict[str, Any]:
    """Record the local backup and upload only when R2 was explicitly enabled."""
    outcome: dict[str, Any] = {"local": "ok", "r2": "skipped"}
    try:
        registry = CloudRegistry(db, vault)
        if registry.active_store():
            try:
                result = registry.put_object(f"backups/{path.name}", path.read_bytes())
                outcome["r2"] = "uploaded"
                outcome["bytes"] = result["bytes"]
            except Exception as exc:
                outcome.update({"r2": "failed", "reason": f"upload failed ({type(exc).__name__})"})
        status = {"name": path.name, "at": now_iso(), **outcome}
        db.execute("INSERT INTO settings (key,value,updated_at,updated_by) VALUES ('cloud.backup_status',?,?,?) "
                    "ON CONFLICT(key) DO UPDATE SET value=excluded.value,updated_at=excluded.updated_at,updated_by=excluded.updated_by",
                    (json.dumps(status), now_iso(), actor))
        db.audit(actor, "backup.create", "backup", path.name, json.dumps({"bytes": path.stat().st_size, "r2": outcome["r2"]}))
    except Exception as exc:
        outcome["recording"] = f"failed ({type(exc).__name__})"
    return outcome


def upload_backup(db: Database, vault: Vault, path) -> dict[str, Any]:
    registry = CloudRegistry(db, vault)
    result = registry.put_object(f"backups/{path.name}", path.read_bytes())
    return result
