"""Deployment-mode detection from the environment (never from request data, which a client controls)."""
from __future__ import annotations

import os
from dataclasses import dataclass

TRUE = {"1", "true", "yes", "on"}
FALSE = {"0", "false", "no", "off"}
CLOUD_ENVS = {"production", "prod", "staging", "cloud"}


def _flag(name: str) -> bool | None:
    raw = (os.environ.get(name) or "").strip().lower()
    if raw in TRUE:
        return True
    if raw in FALSE:
        return False
    return None


def _env_int(name: str, default: int, low: int, high: int) -> int:
    try:
        return max(low, min(high, int(os.environ.get(name, "") or default)))
    except ValueError:
        return default


@dataclass(frozen=True)
class Deployment:
    mode: str  # "cloud" | "local"
    environment: str  # e.g. "production", "staging", "local"
    platform: str  # "railway" | "container" | "local"
    public_origin: str  # https://host when known, else ""
    low_resource: bool

    @property
    def cloud(self) -> bool:
        return self.mode == "cloud"

    @property
    def label(self) -> str:
        return f"Cloud · {self.environment.title()}" if self.cloud else "Local"

    def public(self) -> dict:
        return {"mode": self.mode, "environment": self.environment, "platform": self.platform,
                "label": self.label, "low_resource": self.low_resource}


def public_origin() -> str:
    """https origin from CAREEROS_PUBLIC_URL or Railway's RAILWAY_PUBLIC_DOMAIN; empty when unknown."""
    explicit = (os.environ.get("CAREEROS_PUBLIC_URL") or "").strip().rstrip("/")
    if explicit:
        return explicit
    domain = (os.environ.get("RAILWAY_PUBLIC_DOMAIN") or "").strip().strip("/")
    if domain:
        return domain if domain.startswith(("http://", "https://")) else f"https://{domain}"
    return ""


def detect() -> Deployment:
    railway = bool(os.environ.get("RAILWAY_ENVIRONMENT") or os.environ.get("RAILWAY_ENVIRONMENT_NAME")
                   or os.environ.get("RAILWAY_PUBLIC_DOMAIN") or os.environ.get("RAILWAY_PROJECT_ID"))
    env = (os.environ.get("CAREEROS_ENV") or "").strip().lower()
    if env in ("local", "dev", "development"):
        cloud = False
    else:
        cloud = env in CLOUD_ENVS or railway
    if cloud:
        environment = env if env in CLOUD_ENVS and env != "cloud" else (
            (os.environ.get("RAILWAY_ENVIRONMENT_NAME") or os.environ.get("RAILWAY_ENVIRONMENT") or "production").strip().lower())
        environment = "production" if environment == "prod" else environment
    else:
        environment = "local"
    platform = "railway" if railway else ("container" if cloud else "local")
    low = _flag("CAREEROS_LOW_RESOURCE_MODE")
    return Deployment(mode="cloud" if cloud else "local", environment=environment, platform=platform,
                      public_origin=public_origin(), low_resource=railway if low is None else low)


def worker_count(deployment: Deployment | None = None) -> int:
    """General workers (the sync/scheduler thread is extra). Low-resource mode defaults to 1, otherwise 3."""
    deployment = deployment or detect()
    return _env_int("CAREEROS_WORKERS", 1 if deployment.low_resource else 3, 1, 8)


def secure_cookies() -> bool:
    """CAREEROS_SECURE_COOKIES wins; otherwise on in cloud mode when the public origin is https."""
    flag = _flag("CAREEROS_SECURE_COOKIES")
    if flag is not None:
        return flag
    deployment = detect()
    return deployment.cloud and deployment.public_origin.startswith("https://")


def redirect_base(port: int) -> tuple[str, str]:
    """(base, source) for OAuth redirects: explicit env, then the public cloud origin, then loopback for local use."""
    explicit = (os.environ.get("CAREEROS_MAIL_REDIRECT_BASE") or "").strip().rstrip("/")
    if explicit:
        return explicit, "CAREEROS_MAIL_REDIRECT_BASE"
    deployment = detect()
    if deployment.cloud and deployment.public_origin:
        return deployment.public_origin, "CAREEROS_PUBLIC_URL" if os.environ.get("CAREEROS_PUBLIC_URL") else "RAILWAY_PUBLIC_DOMAIN"
    return f"http://127.0.0.1:{port}", "default"


def redirect_diagnostics(base: str, port: int, request_host: str) -> dict:
    """Compare the browser's host with the OAuth redirect host and name the exact env var to change when they differ."""
    from urllib.parse import urlsplit
    deployment = detect()
    parts = urlsplit(base)
    redirect_host = (parts.hostname or "").lower()
    browser_host = (request_host or "").split(",")[0].strip().lower()
    browser_name = browser_host.rsplit(":", 1)[0] if browser_host.count(":") == 1 else browser_host
    match = not browser_name or browser_name == redirect_host
    source = redirect_base(port)[1]
    fix = None
    if deployment.cloud and parts.scheme != "https":
        fix = (f"Set CAREEROS_MAIL_REDIRECT_BASE=https://{browser_name or 'your-app.up.railway.app'} on the server "
               "(hosted OAuth needs an https redirect).")
    elif not match:
        if deployment.cloud:
            fix = f"Set CAREEROS_MAIL_REDIRECT_BASE=https://{browser_name} (currently {base} from {source})."
        else:
            fix = (f"Open CareerOS at {parts.scheme}://{parts.netloc} (the registered redirect host), "
                   f"or set CAREEROS_MAIL_REDIRECT_BASE={parts.scheme}://{browser_host} and register that redirect.")
    return {"redirect_base": base, "redirect_base_source": source, "redirect_host": redirect_host,
            "browser_host": browser_name, "host_match": match, "fix": fix, "mode": deployment.mode}
