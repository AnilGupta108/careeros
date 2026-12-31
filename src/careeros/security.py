from __future__ import annotations

import base64
import hashlib
import hmac
import json
import os
import secrets
from datetime import datetime, timedelta, timezone
from pathlib import Path

from cryptography.fernet import Fernet, InvalidToken

from .db import Database
from .util import now_iso, parse_iso, sha256_text

MIN_PASSWORD = 12
MAX_FAILED = 5
LOCK_MINUTES = 15
SESSION_HOURS = 12
CHALLENGE_MINUTES = 5
ROLES = ("viewer", "operator", "admin")


def hash_password(password: str) -> str:
    if len(password) < MIN_PASSWORD:
        raise ValueError(f"password must be at least {MIN_PASSWORD} characters")
    salt = os.urandom(16)
    digest = hashlib.scrypt(password.encode(), salt=salt, n=2**14, r=8, p=1, dklen=32)
    return "scrypt$" + base64.b64encode(salt).decode() + "$" + base64.b64encode(digest).decode()


def verify_password(password: str, stored: str) -> bool:
    try:
        _, salt_b64, digest_b64 = stored.split("$")
        salt, expected = base64.b64decode(salt_b64), base64.b64decode(digest_b64)
    except ValueError:
        return False
    actual = hashlib.scrypt(password.encode(), salt=salt, n=2**14, r=8, p=1, dklen=32)
    return hmac.compare_digest(actual, expected)


class Auth:
    def __init__(self, db: Database) -> None:
        self.db = db

    def needs_setup(self) -> bool:
        return self.db.one("SELECT 1 AS x FROM users LIMIT 1") is None

    def create_user(self, username: str, password: str, role: str, actor: str = "system") -> int:
        if role not in ROLES:
            raise ValueError("invalid role")
        username = username.strip()
        if not username or len(username) > 64:
            raise ValueError("invalid username")
        pw = hash_password(password)
        with self.db.tx() as conn:
            uid = conn.execute(
                "INSERT INTO users (username, password_hash, role, created_at) VALUES (?,?,?,?)",
                (username, pw, role, now_iso())).lastrowid
            self.db.audit(actor, "user.create", "user", uid, json.dumps({"role": role}), conn)
        return uid

    def login(self, username: str, password: str) -> dict | None:
        user = self.db.one("SELECT * FROM users WHERE username=?", (username.strip(),))
        if user is None:
            hash_password("x" * MIN_PASSWORD)  # equalise timing for unknown users
            return None
        locked = parse_iso(user["locked_until"])
        if locked and locked > datetime.now(timezone.utc):
            return None
        if user["disabled"] or not verify_password(password, user["password_hash"]):
            if not user["disabled"]:
                failed = user["failed_logins"] + 1
                until = None
                if failed >= MAX_FAILED:
                    until = (datetime.now(timezone.utc) + timedelta(minutes=LOCK_MINUTES)).strftime("%Y-%m-%dT%H:%M:%SZ")
                    failed = 0
                self.db.execute("UPDATE users SET failed_logins=?, locked_until=? WHERE id=?", (failed, until, user["id"]))
                self.db.audit(user["username"], "login.failed", "user", user["id"])
            return None
        if user.get("totp_enabled"):
            return {"mfa_token": self._start_challenge(user, "password")}
        return self.open_session(user)

    def login_external(self, username: str) -> dict | None:
        """Open a session for a pre-existing local account already verified by an identity provider.

        Accounts with two-step verification get a pending challenge ({"mfa_token": ...}) instead of a session.
        """
        user = self.db.one("SELECT * FROM users WHERE lower(username)=?", (username.strip().lower(),))
        if user is None or user["disabled"]:
            return None
        if user.get("totp_enabled"):
            locked = parse_iso(user["locked_until"])
            if locked and locked > datetime.now(timezone.utc):
                return None
            return {"mfa_token": self._start_challenge(user, "supabase")}
        return self.open_session(user)

    def _start_challenge(self, user, via: str) -> str:
        """Short-lived, single-purpose token proving only that the first factor succeeded; it grants no API access."""
        token = secrets.token_urlsafe(32)
        expires = (datetime.now(timezone.utc) + timedelta(minutes=CHALLENGE_MINUTES)).strftime("%Y-%m-%dT%H:%M:%SZ")
        with self.db.tx() as conn:
            conn.execute("DELETE FROM mfa_challenges WHERE expires_at<?", (now_iso(),))
            conn.execute("INSERT INTO mfa_challenges (token_hash, user_id, via, created_at, expires_at) VALUES (?,?,?,?,?)",
                         (sha256_text(token), user["id"], via, now_iso(), expires))
            self.db.audit(user["username"], "login.2fa_required", "user", user["id"], json.dumps({"via": via}), conn=conn)
        return token

    def open_session(self, user, detail: dict | None = None) -> dict:
        token, csrf = secrets.token_urlsafe(32), secrets.token_urlsafe(24)
        expires = (datetime.now(timezone.utc) + timedelta(hours=SESSION_HOURS)).strftime("%Y-%m-%dT%H:%M:%SZ")
        with self.db.tx() as conn:
            conn.execute("UPDATE users SET failed_logins=0, locked_until=NULL WHERE id=?", (user["id"],))
            conn.execute("INSERT INTO sessions (token_hash, user_id, csrf, created_at, expires_at, last_seen) VALUES (?,?,?,?,?,?)",
                         (sha256_text(token), user["id"], csrf, now_iso(), expires, now_iso()))
            self.db.audit(user["username"], "login", "user", user["id"], json.dumps(detail) if detail else "{}", conn=conn)
        return {"token": token, "csrf": csrf, "user": {"id": user["id"], "username": user["username"], "role": user["role"]}}

    def session(self, token: str | None) -> dict | None:
        if not token:
            return None
        row = self.db.one(
            "SELECT s.csrf, s.expires_at, s.view_as, u.id, u.username, u.role, u.disabled, v.username AS view_as_name "
            "FROM sessions s JOIN users u ON u.id=s.user_id LEFT JOIN users v ON v.id=s.view_as AND v.disabled=0 "
            "WHERE s.token_hash=?", (sha256_text(token),))
        if not row or row["disabled"]:
            return None
        expires = parse_iso(row["expires_at"])
        if not expires or expires < datetime.now(timezone.utc):
            return None
        # Only an admin may view another user's workspace; the view is read-only and audited (see api/app.py).
        view_as = row["view_as"] if row["role"] == "admin" and row["view_as_name"] and row["view_as"] != row["id"] else None
        return {"id": row["id"], "username": row["username"], "role": row["role"], "csrf": row["csrf"],
                "owner_id": view_as or row["id"], "view_as": ({"id": view_as, "username": row["view_as_name"]} if view_as else None)}

    def set_view_as(self, token: str, user_id: int | None) -> None:
        self.db.execute("UPDATE sessions SET view_as=? WHERE token_hash=?", (user_id, sha256_text(token)))

    def logout(self, token: str | None) -> None:
        if token:
            self.db.execute("DELETE FROM sessions WHERE token_hash=?", (sha256_text(token),))

    def revoke_user_sessions(self, user_id: int) -> None:
        self.db.execute("DELETE FROM sessions WHERE user_id=?", (user_id,))


def role_allows(role: str, needed: str) -> bool:
    return ROLES.index(role) >= ROLES.index(needed)


class Vault:
    """Write-only credential store encrypted with a local Fernet key (file permissions are the only key protection)."""

    def __init__(self, db: Database, key_path: Path) -> None:
        self.db = db
        if not key_path.exists():
            key_path.write_bytes(Fernet.generate_key())
            try:
                os.chmod(key_path, 0o600)
            except OSError:
                pass
        self._key = key_path.read_bytes()
        self._fernet = Fernet(self._key)

    def encrypt(self, text: str) -> bytes:
        return self._fernet.encrypt(text.encode())

    def decrypt(self, blob: bytes) -> str | None:
        try:
            return self._fernet.decrypt(blob).decode()
        except (InvalidToken, TypeError):
            return None

    def derive_key(self, label: bytes) -> bytes:
        """Purpose-specific 256-bit key (e.g. a hashing pepper) derived from the local secret key."""
        return hmac.new(self._key, label, hashlib.sha256).digest()

    def put(self, name: str, provider: str, secret: str, actor: str) -> None:
        blob = self._fernet.encrypt(secret.encode())
        with self.db.tx() as conn:
            existing = conn.execute("SELECT id FROM credentials WHERE name=?", (name,)).fetchone()
            if existing:
                conn.execute("UPDATE credentials SET ciphertext=?, provider=?, rotated_at=? WHERE id=?",
                             (blob, provider, now_iso(), existing["id"]))
            else:
                conn.execute("INSERT INTO credentials (name, provider, ciphertext, created_at) VALUES (?,?,?,?)",
                             (name, provider, blob, now_iso()))
            self.db.audit(actor, "credential.put", "credential", name, conn=conn)

    def get(self, name: str) -> str | None:
        row = self.db.one("SELECT ciphertext FROM credentials WHERE name=?", (name,))
        if not row:
            return None
        try:
            return self._fernet.decrypt(row["ciphertext"]).decode()
        except InvalidToken:
            return None

    def list(self) -> list[dict]:
        return self.db.query("SELECT id, name, provider, created_at, rotated_at, 'configured' AS value FROM credentials ORDER BY name")

    def delete(self, name: str, actor: str) -> None:
        with self.db.tx() as conn:
            conn.execute("DELETE FROM credentials WHERE name=?", (name,))
            self.db.audit(actor, "credential.delete", "credential", name, conn=conn)
