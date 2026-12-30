"""LinkedIn connector limited to LinkedIn's official self-serve products.

Sign In with LinkedIn using OpenID Connect (openid profile email) and Share on
LinkedIn (w_member_social). No scraping, browser automation, or unofficial
endpoints are used. Documentation relied on:

- https://learn.microsoft.com/en-us/linkedin/shared/authentication/authorization-code-flow
- https://learn.microsoft.com/en-us/linkedin/consumer/integrations/self-serve/sign-in-with-linkedin-v2
- https://learn.microsoft.com/en-us/linkedin/consumer/integrations/self-serve/share-on-linkedin
- https://learn.microsoft.com/en-us/linkedin/marketing/community-management/shares/posts-api
- https://learn.microsoft.com/en-us/linkedin/marketing/community-management/shares/little-text-format
- https://learn.microsoft.com/en-us/linkedin/marketing/integrations/migrations
- https://learn.microsoft.com/en-us/linkedin/shared/authentication/getting-access

The standard 3-legged flow requires client_secret and has no PKCE (PKCE is
documented only for native clients). Access tokens last 60 days; programmatic
refresh tokens are limited to approved partners, so members reconnect on expiry.
"""

from __future__ import annotations

import json
import math
import os
import secrets
import threading
import time
from dataclasses import dataclass
from urllib.parse import urlencode, urlparse

import httpx

from .security import Vault

REQUEST_TIMEOUT = 15.0
OAUTH_STATE_TTL = 600
MAX_POST_CHARS = 3000
DEFAULT_SCOPES = "openid profile email w_member_social"
POST_SCOPE = "w_member_social"
# Marketing version 202611 is listed as Active (sunset 2027-11-16) in the migrations doc.
LINKEDIN_VERSION = os.environ.get("CAREEROS_LINKEDIN_VERSION", "").strip() or "202611"
AUTHORIZE_URL = "https://www.linkedin.com/oauth/v2/authorization"
TOKEN_URL = "https://www.linkedin.com/oauth/v2/accessToken"
USERINFO_URL = "https://api.linkedin.com/v2/userinfo"
POSTS_URL = "https://api.linkedin.com/rest/posts"
SECRET_NAME = "linkedin:client_secret"
VISIBILITIES = ("PUBLIC", "CONNECTIONS")
# Characters reserved by LinkedIn's "little" text format; each must be backslash-escaped.
LITTLE_RESERVED = set("|{}@[]()<>#\\*_~")


class LinkedInError(Exception):
    status_code = 502


class LinkedInNotConfigured(LinkedInError):
    status_code = 503


class LinkedInNotConnected(LinkedInError):
    status_code = 409


class LinkedInAuthError(LinkedInError):
    status_code = 400


class LinkedInPermissionError(LinkedInError):
    status_code = 403


@dataclass(frozen=True)
class PendingAuthorization:
    user_id: int
    actor: str
    scopes: str
    redirect_uri: str
    expires_at: float


def escape_little_text(text: str) -> str:
    return "".join("\\" + ch if ch in LITTLE_RESERVED else ch for ch in text)


class LinkedInService:
    def __init__(self, vault: Vault, client_id: str = "", redirect_base: str = "http://127.0.0.1:8765") -> None:
        self.vault = vault
        self.client_id = client_id.strip()
        self.redirect_base = self._validate_redirect_base(redirect_base)
        self._pending: dict[str, PendingAuthorization] = {}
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
            raise ValueError("LinkedIn OAuth redirect base must use HTTPS or a loopback HTTP address")
        return value.rstrip("/")

    @property
    def redirect_uri(self) -> str:
        return f"{self.redirect_base}/api/linkedin/oauth/callback"

    @staticmethod
    def _credential_name(user_id: int) -> str:
        return f"linkedin:{user_id}"

    def _client_secret(self) -> str:
        return (self.vault.get(SECRET_NAME) or "").strip()

    def _configured(self) -> bool:
        return bool(self.client_id and self._client_secret())

    def _stored(self, user_id: int) -> dict | None:
        raw = self.vault.get(self._credential_name(user_id))
        if raw is None:
            return None
        try:
            data = json.loads(raw)
        except (TypeError, ValueError):
            return None
        return data if isinstance(data, dict) else None

    @staticmethod
    def _expired(token: dict) -> bool:
        expires_at = token.get("expires_at", 0)
        return not isinstance(expires_at, (int, float)) or not math.isfinite(float(expires_at)) or expires_at <= time.time()

    def status(self, user_id: int) -> dict[str, object]:
        token = self._stored(user_id)
        scopes = str(token.get("scope") or "").split() if token else []
        return {
            "configured": self._configured(),
            "connected": token is not None,
            "name": token.get("name") if token else None,
            "email": token.get("email") if token else None,
            "picture": token.get("picture") if token else None,
            "expires_at": token.get("expires_at") if token else None,
            "days_left": max(0, math.ceil((float(token["expires_at"]) - time.time()) / 86400))
                if token and isinstance(token.get("expires_at"), (int, float)) else None,
            "can_post": POST_SCOPE in scopes,
            "expired": bool(token) and self._expired(token),
        }

    def begin_authorization(self, user_id: int, actor: str, scopes: str = DEFAULT_SCOPES) -> str:
        if not self._configured():
            raise LinkedInNotConfigured("LinkedIn client ID and client secret are not configured")
        scope = " ".join(scopes.split())
        if not scope:
            raise LinkedInAuthError("at least one scope is required")
        state = secrets.token_urlsafe(32)
        now = time.time()
        with self._lock:
            self._pending = {k: v for k, v in self._pending.items() if v.expires_at > now}
            self._pending[state] = PendingAuthorization(
                user_id=user_id,
                actor=actor,
                scopes=scope,
                redirect_uri=self.redirect_uri,
                expires_at=now + OAUTH_STATE_TTL,
            )
        params = {
            "response_type": "code",
            "client_id": self.client_id,
            "redirect_uri": self.redirect_uri,
            "state": state,
            "scope": scope,
        }
        return f"{AUTHORIZE_URL}?{urlencode(params)}"

    def cancel_authorization(self, state: str) -> None:
        with self._lock:
            self._pending.pop(state, None)

    def complete_authorization(self, state: str, code: str) -> None:
        if not state:
            raise LinkedInAuthError("missing OAuth state")
        with self._lock:
            pending = self._pending.pop(state, None)
        if not pending or pending.expires_at <= time.time():
            raise LinkedInAuthError("OAuth state is invalid, expired, or already used")
        if not code:
            raise LinkedInAuthError("authorization response did not include a code")
        secret = self._client_secret()
        if not self.client_id or not secret:
            raise LinkedInNotConfigured("LinkedIn client ID and client secret are not configured")
        status, _, data = self._request(
            "POST",
            TOKEN_URL,
            data={
                "grant_type": "authorization_code",
                "code": code,
                "client_id": self.client_id,
                "client_secret": secret,
                "redirect_uri": pending.redirect_uri,
            },
        )
        if status >= 400 or not isinstance(data, dict):
            raise LinkedInAuthError(f"LinkedIn rejected the authorization code (HTTP {status})")
        access_token = data.get("access_token")
        expires_in = data.get("expires_in")
        if not isinstance(access_token, str) or not access_token or not isinstance(expires_in, (int, float)) \
                or not math.isfinite(float(expires_in)):
            raise LinkedInError("LinkedIn returned an incomplete OAuth token")
        refresh_token = data.get("refresh_token")
        granted = str(data.get("scope") or pending.scopes).replace(",", " ")
        profile = self._userinfo(access_token)
        token = {
            "access_token": access_token,
            "refresh_token": refresh_token if isinstance(refresh_token, str) and refresh_token else None,
            "expires_at": time.time() + max(0.0, float(expires_in)),
            "scope": " ".join(granted.split()),
            "connected_at": time.time(),
            **profile,
        }
        self._save(pending.user_id, token, pending.actor)

    def disconnect(self, user_id: int, actor: str) -> None:
        self.vault.delete(self._credential_name(user_id), actor)

    def me(self, user_id: int) -> dict[str, object]:
        token = self._token(user_id)
        profile = self._userinfo(token["access_token"])
        token.update(profile)
        self._save(user_id, token, "linkedin-profile-refresh")
        return dict(profile)

    def create_post(self, user_id: int, text: str, visibility: str = "PUBLIC") -> dict[str, str | None]:
        if visibility not in VISIBILITIES:
            raise LinkedInError("visibility must be PUBLIC or CONNECTIONS")
        text = (text or "").strip()
        if not 1 <= len(text) <= MAX_POST_CHARS:
            raise LinkedInError(f"post text must be 1 to {MAX_POST_CHARS} characters")
        token = self._token(user_id)
        if POST_SCOPE not in str(token.get("scope") or "").split():
            raise LinkedInPermissionError("LinkedIn posting permission (w_member_social) was not granted; reconnect with it")
        sub = token.get("sub")
        if not isinstance(sub, str) or not sub:
            raise LinkedInError("stored LinkedIn profile is incomplete; disconnect and reconnect")
        body = {
            "author": f"urn:li:person:{sub}",
            "commentary": escape_little_text(text),
            "visibility": visibility,
            "distribution": {"feedDistribution": "MAIN_FEED", "targetEntities": [], "thirdPartyDistributionChannels": []},
            "lifecycleState": "PUBLISHED",
            "isReshareDisabledByAuthor": False,
        }
        status, headers, data = self._request(
            "POST",
            POSTS_URL,
            json=body,
            headers={
                "Authorization": f"Bearer {token['access_token']}",
                "LinkedIn-Version": LINKEDIN_VERSION,
                "X-Restli-Protocol-Version": "2.0.0",
                "Content-Type": "application/json",
            },
        )
        self._raise_for_status(status, data)
        post_id = headers.get("x-restli-id") or (data.get("id") if isinstance(data, dict) else None)
        post_id = post_id if isinstance(post_id, str) and post_id else None
        url = f"https://www.linkedin.com/feed/update/{post_id}/" if post_id else None
        return {"id": post_id, "url": url}

    def _token(self, user_id: int) -> dict:
        token = self._stored(user_id)
        if token is None:
            raise LinkedInNotConnected("LinkedIn is not connected")
        if not isinstance(token.get("access_token"), str) or not token["access_token"]:
            raise LinkedInError("stored LinkedIn authorization is invalid; disconnect and reconnect")
        if self._expired(token):
            raise LinkedInAuthError("LinkedIn authorization expired; reconnect LinkedIn")
        return token

    def _save(self, user_id: int, token: dict, actor: str) -> None:
        self.vault.put(self._credential_name(user_id), "linkedin", json.dumps(token, separators=(",", ":")), actor)

    def _userinfo(self, access_token: str) -> dict[str, object]:
        status, _, data = self._request(
            "GET", USERINFO_URL, headers={"Authorization": f"Bearer {access_token}", "Accept": "application/json"}
        )
        self._raise_for_status(status, data)
        if not isinstance(data, dict) or not isinstance(data.get("sub"), str) or not data["sub"]:
            raise LinkedInError("LinkedIn returned an invalid profile response")
        return {
            key: (str(data[key])[:500] if data.get(key) is not None else None)
            for key in ("sub", "name", "given_name", "family_name", "email", "picture")
        }

    @staticmethod
    def _raise_for_status(status: int, data: object) -> None:
        if status < 400:
            return
        if status == 401:
            raise LinkedInAuthError("LinkedIn rejected the access token; reconnect LinkedIn")
        if status == 403:
            raise LinkedInPermissionError("LinkedIn denied permission for this request")
        if status == 429:
            raise LinkedInError("LinkedIn rate limit reached; retry later")
        message = ""
        if isinstance(data, dict):
            message = str(data.get("message") or data.get("error_description") or "")[:300]
        raise LinkedInError(f"LinkedIn request failed with HTTP {status}" + (f": {message}" if message else ""))

    @staticmethod
    def _request(method: str, url: str, **kwargs: object) -> tuple[int, dict[str, str], object]:
        try:
            response = httpx.request(method, url, timeout=REQUEST_TIMEOUT, **kwargs)
        except httpx.RequestError as exc:
            raise LinkedInError("LinkedIn request failed; check connectivity and try again") from exc
        try:
            data = response.json()
        except ValueError:
            data = None
        headers = {str(k).lower(): str(v) for k, v in response.headers.items()}
        return response.status_code, headers, data
