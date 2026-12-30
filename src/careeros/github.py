from __future__ import annotations

import base64
import binascii
import json
import re
import secrets
import threading
import time
from dataclasses import dataclass
from datetime import datetime, timezone
from urllib.parse import quote

import httpx

from .security import Vault

REQUEST_TIMEOUT = 15.0
API_BASE = "https://api.github.com"
DEVICE_CODE_URL = "https://github.com/login/device/code"
ACCESS_TOKEN_URL = "https://github.com/login/oauth/access_token"
DEVICE_GRANT = "urn:ietf:params:oauth:grant-type:device_code"
DEFAULT_DEVICE_SCOPE = "read:user user public_repo"
MAX_TOKEN_LENGTH = 255
MAX_REPOS = 500
MAX_README_CHARS = 200_000
MAX_CONTENT_BYTES = 1_000_000
MAX_TOPICS = 20

NAME_RE = re.compile(r"^[A-Za-z0-9_.-]{1,100}$")
TOPIC_RE = re.compile(r"^[a-z0-9][a-z0-9-]{0,49}$")
PROFILE_LIMITS = {
    "name": 255,
    "bio": 160,
    "blog": 255,
    "location": 255,
    "company": 255,
    "twitter_username": 15,
}
PROFILE_FIELDS = (
    "login", "name", "bio", "blog", "location", "company", "hireable", "twitter_username",
    "email", "avatar_url", "html_url", "public_repos", "followers", "following", "created_at",
)
REPO_FIELDS = (
    "name", "full_name", "description", "topics", "language", "stargazers_count", "forks_count",
    "fork", "private", "archived", "html_url", "homepage", "updated_at", "default_branch",
)


class GitHubError(Exception):
    status_code = 502


class GitHubNotConfigured(GitHubError):
    status_code = 503


class GitHubNotConnected(GitHubError):
    status_code = 409


class GitHubAuthError(GitHubError):
    status_code = 400


class GitHubPermissionError(GitHubError):
    status_code = 403


class GitHubNotFound(GitHubError):
    status_code = 404


class GitHubValidationError(GitHubError):
    status_code = 422


@dataclass
class PendingDevice:
    user_id: int
    actor: str
    device_code: str
    interval: int
    expires_at: float


class GitHubService:
    def __init__(self, vault: Vault, client_id: str = "") -> None:
        self.vault = vault
        self.client_id = client_id
        self._pending: dict[str, PendingDevice] = {}
        self._lock = threading.Lock()

    @staticmethod
    def _credential_name(user_id: int) -> str:
        return f"github:{user_id}"

    # ---- connection -------------------------------------------------------------------

    def _load(self, user_id: int) -> dict:
        raw = self.vault.get(self._credential_name(user_id))
        if raw is None:
            return {}
        try:
            data = json.loads(raw)
        except (TypeError, ValueError):
            return {}
        if not isinstance(data, dict) or not isinstance(data.get("token"), str):
            return {}
        return data

    def _token(self, user_id: int) -> str:
        data = self._load(user_id)
        if not data:
            raise GitHubNotConnected("GitHub is not connected")
        return data["token"]

    def status(self, user_id: int) -> dict[str, object]:
        data = self._load(user_id)
        scopes = data.get("scopes")
        fine_grained = data and not isinstance(scopes, list)
        scope_list = [str(s) for s in scopes] if isinstance(scopes, list) else []
        return {
            "configured": bool(self.client_id),
            "connected": bool(data),
            "needs_reconnect": bool(data.get("needs_reconnect")) if data else False,
            "login": data.get("login") if data else None,
            "kind": data.get("kind") if data else None,
            "scopes": scope_list,
            "can_write_profile": bool(data) and (bool(fine_grained) or "user" in scope_list),
            "can_write_repos": bool(data) and (
                bool(fine_grained) or "repo" in scope_list or "public_repo" in scope_list
            ),
        }

    def connect_token(self, user_id: int, token: str, actor: str) -> dict[str, object]:
        token = (token or "").strip()
        if not token:
            raise GitHubAuthError("a GitHub token is required")
        if len(token) > MAX_TOKEN_LENGTH or re.search(r"\s", token):
            raise GitHubAuthError("the GitHub token format is invalid")
        self._store(user_id, token, "pat", actor, None)
        return self.status(user_id)

    def _store(self, user_id: int, token: str, kind: str, actor: str, fallback_scopes: list[str] | None) -> None:
        response = self._api("GET", "/user", token)
        header = response.headers.get("x-oauth-scopes")
        if header is not None:
            scopes: list[str] | None = [s.strip() for s in header.split(",") if s.strip()]
        else:
            scopes = fallback_scopes
        login = self._json(response).get("login")
        if not isinstance(login, str) or not login:
            raise GitHubError("GitHub returned an invalid user response")
        record = {
            "token": token,
            "kind": kind,
            "scopes": scopes,
            "login": login,
            "connected_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        }
        self.vault.put(self._credential_name(user_id), "github", json.dumps(record, separators=(",", ":")), actor)

    def disconnect(self, user_id: int, actor: str) -> None:
        self.vault.delete(self._credential_name(user_id), actor)

    def mark_needs_reconnect(self, user_id: int, actor: str) -> None:
        data = self._load(user_id)
        if data:
            data["needs_reconnect"] = True
            self.vault.put(self._credential_name(user_id), "github", json.dumps(data, separators=(",", ":")), actor)

    # ---- device flow ------------------------------------------------------------------

    def device_start(self, user_id: int, actor: str, scope: str = DEFAULT_DEVICE_SCOPE) -> dict[str, object]:
        if not self.client_id:
            raise GitHubNotConfigured("GitHub OAuth client ID is not configured")
        data = self._form_post(DEVICE_CODE_URL, {"client_id": self.client_id, "scope": scope})
        device_code = data.get("device_code")
        user_code = data.get("user_code")
        uri = data.get("verification_uri")
        if data.get("error") or not all(isinstance(v, str) and v for v in (device_code, user_code, uri)):
            error = str(data.get("error") or "")
            description = str(data.get("error_description") or "")[:300]
            if error in ("device_flow_disabled", "incorrect_client_credentials"):
                raise GitHubNotConfigured(
                    f"{description or 'GitHub device flow is unavailable for this OAuth App.'} "
                    "Open the OAuth App settings and tick Enable Device Flow, then save."
                )
            raise GitHubError(description or "GitHub did not start the device authorization")
        expires_in = self._int(data.get("expires_in"), 900)
        interval = self._int(data.get("interval"), 5)
        handle = secrets.token_urlsafe(24)
        with self._lock:
            now = time.time()
            self._pending = {k: v for k, v in self._pending.items() if v.expires_at > now}
            self._pending[handle] = PendingDevice(user_id, actor, device_code, interval, now + expires_in)
        return {
            "handle": handle,
            "user_code": user_code,
            "verification_uri": uri,
            "expires_in": expires_in,
            "interval": interval,
        }

    def device_poll(self, user_id: int, handle: str) -> dict[str, object]:
        with self._lock:
            pending = self._pending.get(handle)
            if pending is None or pending.user_id != user_id:
                raise GitHubAuthError("device authorization is unknown; start the connection again")
            if pending.expires_at <= time.time():
                del self._pending[handle]
                return {"status": "expired", "interval": pending.interval}
        data = self._form_post(
            ACCESS_TOKEN_URL,
            {"client_id": self.client_id, "device_code": pending.device_code, "grant_type": DEVICE_GRANT},
        )
        error = data.get("error")
        if error == "authorization_pending":
            return {"status": "pending", "interval": pending.interval}
        if error == "slow_down":
            pending.interval = self._int(data.get("interval"), pending.interval + 5)
            return {"status": "slow_down", "interval": pending.interval}
        if error in ("expired_token", "token_expired"):
            self._drop(handle)
            return {"status": "expired", "interval": pending.interval}
        if error == "access_denied":
            self._drop(handle)
            return {"status": "denied", "interval": pending.interval}
        token = data.get("access_token")
        if error or not isinstance(token, str) or not token:
            self._drop(handle)
            raise GitHubError("GitHub device authorization failed")
        granted = [s for s in re.split(r"[,\s]+", str(data.get("scope") or "")) if s]
        self._store(user_id, token, "oauth", pending.actor, granted)
        self._drop(handle)
        return {"status": "connected", "interval": pending.interval}

    def _drop(self, handle: str) -> None:
        with self._lock:
            self._pending.pop(handle, None)

    # ---- profile ----------------------------------------------------------------------

    def profile(self, user_id: int) -> dict[str, object]:
        data = self._json(self._api("GET", "/user", self._token(user_id)))
        return {key: data.get(key) for key in PROFILE_FIELDS}

    def update_profile(self, user_id: int, fields: dict) -> dict[str, object]:
        payload: dict[str, object] = {}
        for key, value in (fields or {}).items():
            if key == "hireable":
                if not isinstance(value, bool):
                    raise GitHubValidationError("hireable must be true or false")
                payload[key] = value
            elif key in PROFILE_LIMITS:
                if value is None:
                    value = ""
                if not isinstance(value, str):
                    raise GitHubValidationError(f"{key} must be text")
                value = value.strip()
                if "\r" in value or "\n" in value:
                    raise GitHubValidationError(f"{key} must be a single line")
                if len(value) > PROFILE_LIMITS[key]:
                    raise GitHubValidationError(f"{key} must be at most {PROFILE_LIMITS[key]} characters")
                payload[key] = value
        if not payload:
            raise GitHubValidationError("no editable profile fields were provided")
        data = self._json(self._api("PATCH", "/user", self._token(user_id), json=payload))
        return {key: data.get(key) for key in PROFILE_FIELDS}

    # ---- repositories -----------------------------------------------------------------

    def repos(self, user_id: int, limit: int = 50) -> list[dict[str, object]]:
        limit = max(1, min(int(limit), MAX_REPOS))
        token = self._token(user_id)
        result: list[dict[str, object]] = []
        page_size = min(100, limit)
        page = 1
        while len(result) < limit:
            response = self._api(
                "GET", "/user/repos", token,
                params={"affiliation": "owner,collaborator,organization", "sort": "updated",
                        "per_page": page_size, "page": page},
            )
            data = response.json() if response.content else []
            if not isinstance(data, list):
                raise GitHubError("GitHub returned an invalid repository list")
            result.extend(self._repo(item) for item in data if isinstance(item, dict))
            if len(data) < page_size:
                break
            page += 1
        return result[:limit]

    def readme(self, user_id: int, owner: str, repo: str) -> dict[str, object] | None:
        self._check_repo(owner, repo)
        token = self._token(user_id)
        try:
            response = self._api("GET", f"/repos/{quote(owner, safe='')}/{quote(repo, safe='')}/readme", token)
        except GitHubNotFound:
            return None
        data = self._json(response)
        encoded = data.get("content")
        content = ""
        if isinstance(encoded, str) and encoded:
            try:
                content = base64.b64decode(encoded, validate=False).decode("utf-8", errors="replace")
            except (binascii.Error, ValueError) as exc:
                raise GitHubError("GitHub returned an invalid README") from exc
        return {
            "path": data.get("path"),
            "sha": data.get("sha"),
            "content": content[:MAX_README_CHARS],
            "html_url": data.get("html_url"),
        }

    def put_file(
        self, user_id: int, owner: str, repo: str, path: str, content: str, message: str,
        sha: str | None = None, branch: str | None = None,
    ) -> dict[str, object]:
        self._check_repo(owner, repo)
        self._check_path(path)
        if not isinstance(message, str) or not message.strip() or len(message) > 200:
            raise GitHubValidationError("commit message must be 1-200 characters")
        if not isinstance(content, str):
            raise GitHubValidationError("file content must be text")
        raw = content.encode("utf-8")
        if len(raw) > MAX_CONTENT_BYTES:
            raise GitHubValidationError("file content must be at most 1,000,000 bytes")
        payload: dict[str, object] = {"message": message, "content": base64.b64encode(raw).decode("ascii")}
        if sha:
            payload["sha"] = sha
        if branch:
            payload["branch"] = branch
        url = f"/repos/{quote(owner, safe='')}/{quote(repo, safe='')}/contents/{quote(path, safe='/')}"
        data = self._json(self._api("PUT", url, self._token(user_id), json=payload))
        file_info = data.get("content") if isinstance(data.get("content"), dict) else {}
        commit = data.get("commit") if isinstance(data.get("commit"), dict) else {}
        return {
            "commit_sha": commit.get("sha"),
            "html_url": file_info.get("html_url") or commit.get("html_url"),
            "sha": file_info.get("sha"),
        }

    def update_repo(
        self, user_id: int, owner: str, repo: str, description: str | None = None, homepage: str | None = None,
    ) -> dict[str, object]:
        self._check_repo(owner, repo)
        payload: dict[str, object] = {}
        if description is not None:
            if not isinstance(description, str) or len(description) > 350 or re.search(r"[\r\n]", description):
                raise GitHubValidationError("description must be a single line of at most 350 characters")
            payload["description"] = description
        if homepage is not None:
            homepage = homepage.strip() if isinstance(homepage, str) else homepage
            if not isinstance(homepage, str) or len(homepage) > 255 or (
                homepage and not re.match(r"^https?://[^\s/]+\S*$", homepage, re.IGNORECASE)
            ):
                raise GitHubValidationError("homepage must be an http(s) URL or empty")
            payload["homepage"] = homepage
        if not payload:
            raise GitHubValidationError("no repository fields were provided")
        url = f"/repos/{quote(owner, safe='')}/{quote(repo, safe='')}"
        return self._repo(self._json(self._api("PATCH", url, self._token(user_id), json=payload)))

    def set_topics(self, user_id: int, owner: str, repo: str, topics: list[str]) -> list[str]:
        self._check_repo(owner, repo)
        if not isinstance(topics, (list, tuple)):
            raise GitHubValidationError("topics must be a list")
        names: list[str] = []
        for topic in topics:
            if not isinstance(topic, str):
                raise GitHubValidationError("topics must be text")
            name = topic.strip().lower()
            if not TOPIC_RE.match(name):
                raise GitHubValidationError(
                    "topics must be lowercase letters, numbers, or hyphens (max 50 characters, no leading hyphen)"
                )
            if name not in names:
                names.append(name)
        if len(names) > MAX_TOPICS:
            raise GitHubValidationError(f"at most {MAX_TOPICS} topics are allowed")
        url = f"/repos/{quote(owner, safe='')}/{quote(repo, safe='')}/topics"
        data = self._json(self._api("PUT", url, self._token(user_id), json={"names": names}))
        result = data.get("names")
        return [str(n) for n in result] if isinstance(result, list) else names

    def create_repo(
        self, user_id: int, name: str, description: str = "", private: bool = False, auto_init: bool = True,
    ) -> dict[str, object]:
        if not isinstance(name, str) or not NAME_RE.match(name) or name in (".", ".."):
            raise GitHubValidationError("repository name is invalid")
        if not isinstance(description, str) or len(description) > 350 or re.search(r"[\r\n]", description):
            raise GitHubValidationError("description must be a single line of at most 350 characters")
        payload = {"name": name, "description": description, "private": bool(private), "auto_init": bool(auto_init)}
        return self._repo(self._json(self._api("POST", "/user/repos", self._token(user_id), json=payload)))

    def profile_readme(self, user_id: int) -> dict[str, object]:
        login = self._load(user_id).get("login")
        if not isinstance(login, str) or not login:
            raise GitHubNotConnected("GitHub is not connected")
        try:
            self._api("GET", f"/repos/{quote(login, safe='')}/{quote(login, safe='')}", self._token(user_id))
        except GitHubNotFound:
            return {"exists": False, "owner": login, "repo": login, "readme": None}
        return {"exists": True, "owner": login, "repo": login, "readme": self.readme(user_id, login, login)}

    # ---- helpers ----------------------------------------------------------------------

    @staticmethod
    def _int(value: object, default: int) -> int:
        return value if isinstance(value, int) and not isinstance(value, bool) and value > 0 else default

    @staticmethod
    def _check_repo(owner: str, repo: str) -> None:
        for value in (owner, repo):
            if not isinstance(value, str) or not NAME_RE.match(value) or value in (".", ".."):
                raise GitHubValidationError("repository owner or name is invalid")

    @staticmethod
    def _check_path(path: str) -> None:
        if (
            not isinstance(path, str) or not path or len(path) > 255 or path.startswith("/")
            or "\\" in path or re.search(r"[\x00-\x1f]", path)
        ):
            raise GitHubValidationError("file path is invalid")
        for segment in path.split("/"):
            if not segment or segment in (".", ".."):
                raise GitHubValidationError("file path is invalid")

    @staticmethod
    def _repo(data: dict) -> dict[str, object]:
        result = {key: data.get(key) for key in REPO_FIELDS}
        owner = data.get("owner")
        result["owner"] = owner.get("login") if isinstance(owner, dict) else None
        if not isinstance(result["topics"], list):
            result["topics"] = []
        return result

    @staticmethod
    def _json(response: httpx.Response) -> dict:
        try:
            data = response.json()
        except ValueError as exc:
            raise GitHubError("GitHub returned an invalid response") from exc
        if not isinstance(data, dict):
            raise GitHubError("GitHub returned an invalid response")
        return data

    @staticmethod
    def _request(method: str, url: str, **kwargs: object) -> httpx.Response:
        try:
            return httpx.request(method, url, timeout=REQUEST_TIMEOUT, **kwargs)
        except httpx.RequestError as exc:
            raise GitHubError("GitHub request failed; check connectivity and try again") from exc

    def _form_post(self, url: str, data: dict[str, str]) -> dict:
        response = self._request("POST", url, data=data, headers={"Accept": "application/json", "User-Agent": "CareerOS"})
        if response.status_code >= 400:
            raise GitHubError(f"GitHub device authorization failed with HTTP {response.status_code}")
        return self._json(response)

    def _api(self, method: str, path: str, token: str, **kwargs: object) -> httpx.Response:
        headers = {
            "Accept": "application/vnd.github+json",
            "X-GitHub-Api-Version": "2022-11-28",
            "User-Agent": "CareerOS",
            "Authorization": f"Bearer {token}",
        }
        response = self._request(method, API_BASE + path, headers=headers, **kwargs)
        status = response.status_code
        if status < 400:
            return response
        if status == 401:
            raise GitHubAuthError("GitHub rejected the token; reconnect GitHub")
        if status in (403, 429):
            if response.headers.get("x-ratelimit-remaining") == "0":
                raise GitHubError(f"GitHub rate limit reached; retry after {self._reset_time(response)}")
            if status == 403:
                needed = "the 'user' scope" if path == "/user" and method == "PATCH" else (
                    "the 'public_repo' scope (or Contents/Administration write access for fine-grained tokens)"
                )
                raise GitHubPermissionError(f"GitHub denied this request; the token likely lacks {needed}")
            raise GitHubError("GitHub rate limit reached; retry later")
        if status == 404:
            raise GitHubNotFound("GitHub resource not found")
        if status == 422:
            raise GitHubValidationError(self._validation_message(response))
        raise GitHubError(f"GitHub request failed with HTTP {status}")

    @staticmethod
    def _reset_time(response: httpx.Response) -> str:
        try:
            reset = int(response.headers.get("x-ratelimit-reset", ""))
            return datetime.fromtimestamp(reset, timezone.utc).strftime("%Y-%m-%d %H:%M:%S UTC")
        except (ValueError, OverflowError, OSError):
            return "later"

    @staticmethod
    def _validation_message(response: httpx.Response) -> str:
        try:
            body = response.json()
        except ValueError:
            body = {}
        message = str(body.get("message") or "validation failed") if isinstance(body, dict) else "validation failed"
        errors = body.get("errors") if isinstance(body, dict) else None
        if isinstance(errors, list) and errors:
            first = errors[0]
            if isinstance(first, dict):
                first = first.get("message") or ", ".join(f"{k}={v}" for k, v in first.items())
            message = f"{message}: {first}"
        return message[:300]
