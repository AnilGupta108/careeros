"""Optional TOTP (RFC 6238) second factor with single-use recovery codes, implemented with the standard library only.

SHA-1, 6 digits and a 30-second step are used because every mainstream authenticator app supports them.
TOTP secrets are encrypted at rest with the local Vault key; recovery codes are stored only as peppered HMAC-SHA256 hashes.
"""
from __future__ import annotations

import base64
import hashlib
import hmac
import json
import secrets
import struct
import time
from datetime import datetime, timedelta, timezone
from urllib.parse import quote

from .db import Database
from .security import LOCK_MINUTES, MAX_FAILED, Auth, Vault
from .util import now_iso, parse_iso, sha256_text

ISSUER = "CareerOS"
DIGITS = 6
STEP_SECONDS = 30
DRIFT_STEPS = 1
RECOVERY_COUNT = 10
RECOVERY_ALPHABET = "23456789ABCDEFGHJKLMNPQRSTUVWXYZ"  # 32 symbols; no 0/O or 1/I to avoid misreading
CHALLENGE_MAX_ATTEMPTS = 5


def hotp(key: bytes, counter: int, digits: int = DIGITS, digest=hashlib.sha1) -> str:
    """RFC 4226 HOTP with dynamic truncation."""
    mac = hmac.new(key, struct.pack(">Q", counter), digest).digest()
    offset = mac[-1] & 0x0F
    value = struct.unpack(">I", mac[offset:offset + 4])[0] & 0x7FFFFFFF
    return str(value % (10 ** digits)).zfill(digits)


def time_step(at: float, step: int = STEP_SECONDS) -> int:
    return int(at // step)


def totp(key: bytes, at: float, digits: int = DIGITS, step: int = STEP_SECONDS, digest=hashlib.sha1) -> str:
    """RFC 6238 TOTP with T0 = 0."""
    return hotp(key, time_step(at, step), digits, digest)


def new_secret() -> str:
    """160-bit random key as unpadded base32 (the RFC 4226 recommended key length)."""
    return base64.b32encode(secrets.token_bytes(20)).decode().rstrip("=")


def decode_secret(secret: str) -> bytes:
    cleaned = secret.replace(" ", "").upper()
    return base64.b32decode(cleaned + "=" * (-len(cleaned) % 8))


def otpauth_uri(secret: str, account: str) -> str:
    label = quote(f"{ISSUER}:{account}", safe=":@")
    return (f"otpauth://totp/{label}?secret={secret}&issuer={quote(ISSUER)}"
            f"&algorithm=SHA1&digits={DIGITS}&period={STEP_SECONDS}")


def normalise_code(code: str) -> str:
    return "".join(str(code or "").split()).replace("-", "")


def match_step(key: bytes, code: str, at: float, last_step: int = 0, window: int = DRIFT_STEPS) -> int | None:
    """Return the matching time step within +/- window that is newer than last_step, else None.

    Every candidate step is compared (constant-time) so timing does not reveal which step matched.
    """
    code = normalise_code(code)
    if len(code) != DIGITS or not code.isdigit():
        return None
    now = time_step(at)
    found = None
    for step in range(now - window, now + window + 1):
        if hmac.compare_digest(hotp(key, step), code) and step > last_step and found is None:
            found = step
    return found


def new_recovery_codes(count: int = RECOVERY_COUNT) -> list[str]:
    codes = []
    for _ in range(count):
        raw = "".join(secrets.choice(RECOVERY_ALPHABET) for _ in range(10))
        codes.append(f"{raw[:5]}-{raw[5:]}")
    return codes


def normalise_recovery(code: str) -> str:
    cleaned = normalise_code(code).upper()
    return cleaned if len(cleaned) == 10 and all(c in RECOVERY_ALPHABET for c in cleaned) else ""


class MfaError(Exception):
    def __init__(self, message: str, status_code: int = 400) -> None:
        super().__init__(message)
        self.status_code = status_code


class TwoFactor:
    """Per-user TOTP enrolment, verification, recovery codes and the sign-in challenge."""

    def __init__(self, db: Database, vault: Vault, auth: Auth, clock=time.time) -> None:
        self.db, self.vault, self.auth, self.clock = db, vault, auth, clock
        self._pepper = vault.derive_key(b"careeros-recovery-codes-v1")

    # ---------- helpers ----------
    def _user(self, user_id: int) -> dict | None:
        return self.db.one("SELECT * FROM users WHERE id=?", (user_id,))

    def _hash_recovery(self, normalised: str, salt: bytes | None = None) -> str:
        salt = salt or secrets.token_bytes(16)
        digest = hmac.new(self._pepper, salt + normalised.encode(), hashlib.sha256).hexdigest()
        return f"hmac-sha256${salt.hex()}${digest}"

    def _recovery_matches(self, normalised: str, stored: str) -> bool:
        try:
            _, salt_hex, _ = stored.split("$")
            salt = bytes.fromhex(salt_hex)
        except ValueError:
            return False
        return hmac.compare_digest(self._hash_recovery(normalised, salt), stored)

    def _replace_recovery_codes(self, conn, user_id: int) -> list[str]:
        codes = new_recovery_codes()
        conn.execute("DELETE FROM recovery_codes WHERE user_id=?", (user_id,))
        for code in codes:
            conn.execute("INSERT INTO recovery_codes (user_id, code_hash, created_at) VALUES (?,?,?)",
                         (user_id, self._hash_recovery(normalise_recovery(code)), now_iso()))
        return codes

    def _key(self, user: dict) -> bytes | None:
        if not user.get("totp_secret_enc"):
            return None
        secret = self.vault.decrypt(user["totp_secret_enc"])
        return decode_secret(secret) if secret else None

    def is_locked(self, user: dict) -> bool:
        locked = parse_iso(user.get("locked_until"))
        return bool(locked and locked > datetime.now(timezone.utc))

    def register_failure(self, user: dict, action: str = "2fa.failed") -> None:
        """Count a bad second-factor proof against the same lockout counter as bad passwords."""
        with self.db.tx() as conn:
            row = conn.execute("SELECT failed_logins FROM users WHERE id=?", (user["id"],)).fetchone()
            failed, until = (row["failed_logins"] if row else 0) + 1, None
            if failed >= MAX_FAILED:
                until = (datetime.now(timezone.utc) + timedelta(minutes=LOCK_MINUTES)).strftime("%Y-%m-%dT%H:%M:%SZ")
                failed = 0
                conn.execute("DELETE FROM mfa_challenges WHERE user_id=?", (user["id"],))
            conn.execute("UPDATE users SET failed_logins=?, locked_until=? WHERE id=?", (failed, until, user["id"]))
            self.db.audit(user["username"], action, "user", user["id"], json.dumps({"locked": bool(until)}), conn=conn)

    def _clear_failures(self, user_id: int) -> None:
        self.db.execute("UPDATE users SET failed_logins=0 WHERE id=?", (user_id,))

    # ---------- status / enrolment ----------
    def status(self, user_id: int) -> dict:
        user = self._user(user_id) or {}
        remaining = self.db.one("SELECT COUNT(*) n FROM recovery_codes WHERE user_id=? AND used_at IS NULL", (user_id,))["n"]
        enabled = bool(user.get("totp_enabled"))
        return {"enabled": enabled, "pending": bool(user.get("totp_secret_enc")) and not enabled,
                "recovery_codes_remaining": remaining if enabled else 0}

    def begin(self, user_id: int) -> dict:
        user = self._user(user_id)
        if not user:
            raise MfaError("not found", 404)
        if user["totp_enabled"]:
            raise MfaError("two-step verification is already on; turn it off first to enrol a new device", 409)
        secret = new_secret()
        with self.db.tx() as conn:
            conn.execute("UPDATE users SET totp_secret_enc=?, totp_enabled=0, totp_last_step=0 WHERE id=?",
                         (self.vault.encrypt(secret), user_id))
            self.db.audit(user["username"], "2fa.enrol_started", "user", user_id, conn=conn)
        return {"secret": secret, "otpauth_uri": otpauth_uri(secret, user["username"]), "issuer": ISSUER,
                "account": user["username"], "digits": DIGITS, "period": STEP_SECONDS, "algorithm": "SHA1"}

    def confirm(self, user_id: int, code: str) -> list[str]:
        user = self._user(user_id)
        if not user or user["totp_enabled"] or not user["totp_secret_enc"]:
            raise MfaError("start enrolment first", 409)
        if self.is_locked(user):
            raise MfaError("too many attempts; try again later", 429)
        key = self._key(user)
        step = match_step(key, code, self.clock(), 0) if key else None
        if step is None:
            self.register_failure(user)
            raise MfaError("that code did not match; check the device clock and try the newest code")
        with self.db.tx() as conn:
            changed = conn.execute("UPDATE users SET totp_enabled=1, totp_last_step=?, failed_logins=0 WHERE id=? AND totp_enabled=0",
                                   (step, user_id)).rowcount
            if not changed:
                raise MfaError("start enrolment first", 409)
            codes = self._replace_recovery_codes(conn, user_id)
            self.db.audit(user["username"], "2fa.enabled", "user", user_id, conn=conn)
        return codes

    # ---------- verification ----------
    def verify_totp(self, user: dict, code: str) -> bool:
        """Accept a current TOTP code once (replay protection via the last accepted time step)."""
        key = self._key(user) if user.get("totp_enabled") else None
        if not key:
            return False
        step = match_step(key, code, self.clock(), int(user.get("totp_last_step") or 0))
        if step is None:
            return False
        with self.db.tx() as conn:
            return bool(conn.execute("UPDATE users SET totp_last_step=? WHERE id=? AND totp_last_step<?",
                                     (step, user["id"], step)).rowcount)

    def use_recovery_code(self, user: dict, code: str) -> bool:
        normalised = normalise_recovery(code)
        if not normalised or not user.get("totp_enabled"):
            return False
        rows = self.db.query("SELECT id, code_hash FROM recovery_codes WHERE user_id=? AND used_at IS NULL", (user["id"],))
        match = None
        for row in rows:
            if self._recovery_matches(normalised, row["code_hash"]) and match is None:
                match = row["id"]
        if match is None:
            return False
        with self.db.tx() as conn:
            used = conn.execute("UPDATE recovery_codes SET used_at=? WHERE id=? AND used_at IS NULL", (now_iso(), match)).rowcount
            if used:
                left = conn.execute("SELECT COUNT(*) n FROM recovery_codes WHERE user_id=? AND used_at IS NULL", (user["id"],)).fetchone()["n"]
                self.db.audit(user["username"], "2fa.recovery_code_used", "user", user["id"], json.dumps({"remaining": left}), conn=conn)
        return bool(used)

    def verify_any(self, user: dict, code: str) -> str | None:
        """Return 'totp' or 'recovery' when the proof is valid, else None."""
        if self.verify_totp(user, code):
            return "totp"
        if self.use_recovery_code(user, code):
            return "recovery"
        return None

    def _require_proof(self, user_id: int, code: str, allow_recovery: bool) -> dict:
        user = self._user(user_id)
        if not user or not user["totp_enabled"]:
            raise MfaError("two-step verification is not on", 409)
        if self.is_locked(user):
            raise MfaError("too many attempts; try again later", 429)
        ok = self.verify_any(user, code) if allow_recovery else self.verify_totp(user, code)
        if not ok:
            self.register_failure(user)
            raise MfaError("invalid code")
        self._clear_failures(user_id)
        return user

    # ---------- management ----------
    def disable(self, user_id: int, code: str) -> None:
        user = self._require_proof(user_id, code, allow_recovery=True)
        self._clear(user_id)
        self.db.audit(user["username"], "2fa.disabled", "user", user_id)

    def regenerate(self, user_id: int, code: str) -> list[str]:
        user = self._require_proof(user_id, code, allow_recovery=False)
        with self.db.tx() as conn:
            codes = self._replace_recovery_codes(conn, user_id)
            self.db.audit(user["username"], "2fa.recovery_regenerated", "user", user_id, conn=conn)
        return codes

    def _clear(self, user_id: int) -> None:
        with self.db.tx() as conn:
            conn.execute("UPDATE users SET totp_secret_enc=NULL, totp_enabled=0, totp_last_step=0 WHERE id=?", (user_id,))
            conn.execute("DELETE FROM recovery_codes WHERE user_id=?", (user_id,))
            conn.execute("DELETE FROM mfa_challenges WHERE user_id=?", (user_id,))

    def reset(self, user_id: int, actor: str, action: str = "2fa.admin_reset") -> bool:
        user = self._user(user_id)
        if not user:
            return False
        self._clear(user_id)
        self.db.execute("UPDATE users SET failed_logins=0, locked_until=NULL WHERE id=?", (user_id,))
        self.db.audit(actor, action, "user", user_id, json.dumps({"username": user["username"]}))
        return True

    # ---------- sign-in challenge ----------
    def complete(self, token: str | None, code: str) -> dict:
        """Finish a pending sign-in. Raises MfaError with a generic message on any failure."""
        if not token:
            raise MfaError("sign-in step expired; enter your password again", 401)
        token_hash = sha256_text(token)
        row = self.db.one("SELECT * FROM mfa_challenges WHERE token_hash=?", (token_hash,))
        expires = parse_iso(row["expires_at"]) if row else None
        if not row or not expires or expires < datetime.now(timezone.utc) or row["attempts"] >= CHALLENGE_MAX_ATTEMPTS:
            if row:
                self.db.execute("DELETE FROM mfa_challenges WHERE token_hash=?", (token_hash,))
            raise MfaError("sign-in step expired; enter your password again", 401)
        user = self._user(row["user_id"])
        if not user or user["disabled"] or not user["totp_enabled"] or self.is_locked(user):
            self.db.execute("DELETE FROM mfa_challenges WHERE token_hash=?", (token_hash,))
            raise MfaError("sign-in step expired; enter your password again", 401)
        with self.db.tx() as conn:
            conn.execute("UPDATE mfa_challenges SET attempts=attempts+1 WHERE token_hash=?", (token_hash,))
        method = self.verify_any(user, code)
        if not method:
            self.register_failure(user, "login.2fa_failed")
            if row["attempts"] + 1 >= CHALLENGE_MAX_ATTEMPTS:
                self.db.execute("DELETE FROM mfa_challenges WHERE token_hash=?", (token_hash,))
            raise MfaError("invalid code", 401)
        with self.db.tx() as conn:  # single use: only the request that deletes the challenge gets a session
            consumed = conn.execute("DELETE FROM mfa_challenges WHERE token_hash=?", (token_hash,)).rowcount
        if not consumed:
            raise MfaError("sign-in step expired; enter your password again", 401)
        return self.auth.open_session(user, {"via": row["via"], "second_factor": method})
