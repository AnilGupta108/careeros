from __future__ import annotations

import json
import re
import time
from datetime import datetime, timedelta, timezone
from urllib.parse import urlparse

import httpx

from .db import Database
from .security import Vault
from .util import now_iso

KEY_NAME = "llm:api_key"  # key of the first ("primary") provider; others use llm:key:<id>
TIMEOUT = 60.0
MAX_PROVIDERS = 6
MAX_PROBE = 8
# provider -> default endpoint, wire format, whether an API key is required, and light models that are tried
# automatically (same provider, same key) when the chosen models are rate-limited, overloaded, or unavailable.
PROVIDERS: dict[str, dict] = {
    "gemini": {"label": "Google Gemini", "base_url": "https://generativelanguage.googleapis.com/v1beta/openai",
               "format": "openai", "key": True, "model": "gemini-3.5-flash-lite",
               "fallbacks": ["gemini-flash-lite-latest", "gemini-3.5-flash-lite"]},
    "openai": {"label": "OpenAI", "base_url": "https://api.openai.com/v1", "format": "openai", "key": True,
               "model": "gpt-4o-mini", "fallbacks": ["gpt-4o-mini"]},
    "anthropic": {"label": "Anthropic Claude", "base_url": "https://api.anthropic.com/v1", "format": "anthropic",
                  "key": True, "model": "claude-3-5-haiku-latest", "fallbacks": ["claude-3-5-haiku-latest"]},
    "xai": {"label": "xAI Grok", "base_url": "https://api.x.ai/v1", "format": "openai", "key": True, "model": ""},
    "groq": {"label": "Groq", "base_url": "https://api.groq.com/openai/v1", "format": "openai", "key": True, "model": ""},
    "ollama": {"label": "Ollama (local)", "base_url": "http://127.0.0.1:11434/v1", "format": "openai", "key": False,
               "model": "llama3.1"},
    "openai_compatible": {"label": "Other OpenAI-compatible (LM Studio, OpenRouter, vLLM…)", "base_url": "",
                          "format": "openai", "key": False, "model": ""},
}
DEFAULT = {"id": "primary", "enabled": False, "provider": "", "model": "", "fallback_model": "", "base_url": "",
           "temperature": 0.2, "max_tokens": 700, "auto_fallback": True}
NON_CHAT = re.compile(r"embed|tts|image|audio|transcri|live|robotics|computer-use|whisper|dall-e|moderation|banana|veo|imagen",
                      re.I)
# How long to skip a provider after a failure, by kind. Rate limits honour Retry-After (capped).
COOLDOWN = {"auth": 1800, "quota": 120, "overload": 30, "network": 30}


class LLMError(Exception):
    def __init__(self, message: str, kind: str = "error"):
        super().__init__(message)
        self.kind = kind


def key_name(entry_id: str) -> str:
    return KEY_NAME if entry_id == "primary" else f"llm:key:{entry_id}"


def _split(models: str | None) -> list[str]:
    return [m for m in re.split(r"[,\s]+", str(models or "")) if m]


def model_list(entry: dict) -> list[str]:
    """Main model, then the user's fallback models, then the provider's light defaults (unless turned off)."""
    auto = PROVIDERS.get(entry["provider"], {}).get("fallbacks", []) if entry.get("auto_fallback", True) else []
    out: list[str] = []
    for m in [entry["model"], *_split(entry.get("fallback_model")), *auto]:
        if m and m not in out:
            out.append(m)
    return out


def _setting(db: Database, key: str, default):
    row = db.one("SELECT value FROM settings WHERE key=?", (key,))
    return json.loads(row["value"]) if row else default


def _put_setting(db: Database, key: str, value, actor: str) -> None:
    db.execute("INSERT INTO settings (key, value, updated_at, updated_by) VALUES (?,?,?,?) ON CONFLICT(key) DO UPDATE SET "
               "value=excluded.value, updated_at=excluded.updated_at, updated_by=excluded.updated_by",
               (key, json.dumps(value), now_iso(), actor))


def get_chain(db: Database) -> list[dict]:
    """Ordered providers. A pre-chain single configuration ('llm.config') is read as the primary entry."""
    chain = _setting(db, "llm.chain", None)
    if chain is None:
        legacy = _setting(db, "llm.config", None)
        chain = [{**DEFAULT, **legacy, "id": "primary"}] if legacy else []
    return [{**DEFAULT, **entry} for entry in chain]


def get_config(db: Database) -> dict:
    """Primary entry, with `enabled` true when any provider is enabled (used to show AI features)."""
    chain = get_chain(db)
    primary = next((e for e in chain if e["id"] == "primary"), chain[0] if chain else dict(DEFAULT))
    return {**primary, "enabled": any(e["enabled"] for e in chain)}


def _check_base_url(url: str) -> str:
    parsed = urlparse(url)
    local = parsed.hostname in ("127.0.0.1", "localhost", "::1")
    if parsed.scheme not in ("http", "https") or not parsed.hostname or parsed.username or parsed.password:
        raise LLMError("base URL must be an http(s) URL without embedded credentials")
    if parsed.scheme == "http" and not local:
        raise LLMError("use https for remote model servers; plain http is allowed only for a model on this computer")
    url = url.rstrip("/")
    # Gemini's native base URL was entered; CareerOS speaks its OpenAI-compatible endpoint under the same path.
    if parsed.hostname == "generativelanguage.googleapis.com" and url.endswith("/v1beta"):
        url += "/openai"
    return url


def save_config(db: Database, vault: Vault, body: dict, actor: str) -> dict:
    """Create or update one provider in the chain (id 'primary' when omitted)."""
    provider = str(body.get("provider") or "")
    if provider not in PROVIDERS:
        raise LLMError(f"provider must be one of {sorted(PROVIDERS)}")
    spec = PROVIDERS[provider]
    entry_id = str(body.get("id") or "primary")
    if not re.fullmatch(r"[a-z0-9-]{1,40}", entry_id):
        raise LLMError("invalid provider id")
    model = str(body.get("model") or spec["model"]).strip()[:120]
    base_url = _check_base_url(str(body.get("base_url") or spec["base_url"]).strip())
    if not model:
        raise LLMError("enter a model name")
    try:
        temperature = min(max(float(body.get("temperature", DEFAULT["temperature"])), 0.0), 1.0)
        max_tokens = min(max(int(body.get("max_tokens", DEFAULT["max_tokens"])), 64), 4000)
    except (TypeError, ValueError):
        raise LLMError("temperature and max tokens must be numbers")
    fallbacks = [m[:120] for m in _split(body.get("fallback_model")) if m != model][:5]
    entry = {"id": entry_id, "enabled": bool(body.get("enabled")), "provider": provider, "model": model,
             "base_url": base_url, "fallback_model": ", ".join(fallbacks),
             "auto_fallback": bool(body.get("auto_fallback", True)), "temperature": temperature, "max_tokens": max_tokens}
    key = str(body.get("api_key") or "").strip()
    if key:
        vault.put(key_name(entry_id), provider, key, actor)
    if entry["enabled"] and spec["key"] and not key and vault.get(key_name(entry_id)) is None:
        raise LLMError(f"{spec['label']} needs an API key")
    chain = get_chain(db)
    if any(e["id"] == entry_id for e in chain):
        chain = [entry if e["id"] == entry_id else e for e in chain]
    else:
        if len(chain) >= MAX_PROVIDERS:
            raise LLMError(f"at most {MAX_PROVIDERS} AI providers")
        chain.append(entry)
    _put_setting(db, "llm.chain", chain, actor)
    db.audit(actor, "llm.configure", "llm", entry_id,
             json.dumps({k: entry[k] for k in ("provider", "enabled", "model", "fallback_model", "base_url")}))
    return public_config(db, vault)


def remove_provider(db: Database, vault: Vault, entry_id: str, actor: str) -> dict:
    chain = [e for e in get_chain(db) if e["id"] != entry_id]
    vault.delete(key_name(entry_id), actor)
    _put_setting(db, "llm.chain", chain, actor)
    return public_config(db, vault)


def reorder(db: Database, vault: Vault, ids: list[str], actor: str) -> dict:
    chain = {e["id"]: e for e in get_chain(db)}
    if sorted(ids) != sorted(chain):
        raise LLMError("the new order must list every configured provider exactly once")
    _put_setting(db, "llm.chain", [chain[i] for i in ids], actor)
    db.audit(actor, "llm.reorder", "llm", "", json.dumps(ids))
    return public_config(db, vault)


def _cooldowns(db: Database) -> dict:
    now = datetime.now(timezone.utc)
    return {k: v for k, v in _setting(db, "llm.cooldown", {}).items()
            if datetime.fromisoformat(v["until"].replace("Z", "+00:00")) > now}


def _cool(db: Database, entry_id: str, kind: str, seconds: float | None = None) -> None:
    """Pause a provider (entry_id) or one model of a provider ("<entry_id>|<model>")."""
    if kind not in COOLDOWN:
        return
    wait = min(seconds if seconds is not None else COOLDOWN[kind], 600 if kind == "quota" else COOLDOWN[kind])
    until = (datetime.now(timezone.utc) + timedelta(seconds=wait)).strftime("%Y-%m-%dT%H:%M:%SZ")
    _put_setting(db, "llm.cooldown", {**_cooldowns(db), entry_id: {"until": until, "reason": kind}}, "llm")


def clear_cooldowns(db: Database, actor: str) -> None:
    _put_setting(db, "llm.cooldown", {}, actor)
    db.audit(actor, "llm.resume", "llm", "")


def _paused_models(cool: dict, entry_id: str) -> dict:
    prefix = f"{entry_id}|"
    return {k[len(prefix):]: v for k, v in cool.items() if k.startswith(prefix)}


def public_config(db: Database, vault: Vault) -> dict:
    cool = _cooldowns(db)
    chain = [{**e, "label": PROVIDERS.get(e["provider"], {}).get("label", e["provider"]),
              "has_api_key": vault.get(key_name(e["id"])) is not None, "cooldown": cool.get(e["id"]),
              "models_tried": model_list(e), "paused_models": _paused_models(cool, e["id"])}
             for e in get_chain(db)]
    primary = get_config(db)
    return {**primary, "has_api_key": vault.get(key_name(primary["id"])) is not None, "chain": chain,
            "providers": {k: {kk: v.get(kk) for kk in ("label", "base_url", "key", "model", "fallbacks")}
                          for k, v in PROVIDERS.items()}}


def _log(db: Database, purpose: str, entry: dict, model: str, ok: bool, status: int | None, latency: int,
         usage: dict, error: str = "") -> None:
    db.execute("INSERT INTO llm_calls (at, purpose, provider_id, provider, model, ok, status, latency_ms, input_tokens,"
               " output_tokens, error) VALUES (?,?,?,?,?,?,?,?,?,?,?)",
               (now_iso(), purpose[:40], entry["id"], entry["provider"], model[:120], int(ok), status, latency,
                usage.get("in"), usage.get("out"), error[:300]))


def _call(entry: dict, key: str, system: str, user: str, client: httpx.Client, json_mode: bool,
          skip: frozenset = frozenset(), exhausted: list | None = None, retries: int = 3) -> dict:
    """One provider: each of its models in turn (see model_list), with short retries on overload.
    Models that hit a rate limit are appended to `exhausted` as (model, retry_after) so the caller can skip them."""
    spec = PROVIDERS[entry["provider"]]
    base = _check_base_url(entry["base_url"])
    if spec["format"] == "anthropic":
        url = f"{base}/messages"
        headers = {"x-api-key": key, "anthropic-version": "2023-06-01", "content-type": "application/json"}
        payload = {"max_tokens": entry["max_tokens"], "temperature": entry["temperature"], "system": system,
                   "messages": [{"role": "user", "content": user}]}
    else:
        url = f"{base}/chat/completions"
        headers = {"content-type": "application/json", **({"authorization": f"Bearer {key}"} if key else {})}
        payload = {"max_tokens": entry["max_tokens"], "temperature": entry["temperature"],
                   "messages": [{"role": "system", "content": system}, {"role": "user", "content": user}]}
        if json_mode:
            payload["response_format"] = {"type": "json_object"}
    models = [m for m in model_list(entry) if m not in skip]
    if not models:
        err = LLMError("every model of this provider is rate-limited right now", "quota")
        err.model = entry["model"]
        raise err
    response, used, timed_out = None, models[0], False
    for used in models:
        payload["model"] = used
        try:
            for attempt in range(retries):
                response = client.post(url, headers=headers, json=payload)
                if response.status_code not in (502, 503) or attempt == retries - 1:
                    break
                time.sleep(2 * (attempt + 1))  # brief back-off: providers report temporary overload this way
        except httpx.TimeoutException:
            timed_out, response = True, None
            continue  # an overloaded model may simply not answer in time: try the fallback
        except httpx.HTTPError as exc:
            raise LLMError(f"could not reach the model server ({exc.__class__.__name__})", "network") from exc
        if response.status_code == 429 and exhausted is not None:
            try:
                exhausted.append((used, float(response.headers.get("retry-after", ""))))
            except ValueError:
                exhausted.append((used, None))
        # Rate limits and overload are often per model (e.g. Gemini free-tier quotas), and a model may be retired
        # or not offered to this key: try the next model of the same provider.
        if response.status_code not in (404, 429, 502, 503):
            break
    if response is None:
        err = LLMError(f"model '{used}' did not answer within {TIMEOUT:.0f} seconds" if timed_out
                       else "could not reach the model server", "network")
        err.model = used
        raise err

    def provider_message() -> str:
        try:
            data = response.json()
            data = data[0] if isinstance(data, list) and data else data
            err = data.get("error") if isinstance(data, dict) else None
            message = str(err.get("message") or "") if isinstance(err, dict) else str(err or "")
        except ValueError:
            message = ""
        message = message.replace(key, "***") if key else message
        return f": {message[:200]}" if message else ""

    status = response.status_code
    if status in (401, 403) or (status == 400 and "api key" in response.text.lower()):
        err = LLMError("the provider rejected the API key", "auth")
    elif status == 404:
        err = LLMError(f"the provider does not offer model '{used}' here{provider_message()}", "config")
    elif status == 429:
        err = LLMError(f"the provider rate limit or quota was reached for '{used}'{provider_message()[:160]}", "quota")
        try:
            err.retry_after = float(response.headers.get("retry-after", ""))
        except ValueError:
            err.retry_after = None
    elif status in (502, 503):
        err = LLMError(f"model '{used}' is temporarily overloaded at the provider; try again shortly or pick another model", "overload")
    elif status >= 400:
        err = LLMError(f"the provider returned HTTP {status}{provider_message()}", "overload" if status >= 500 else "config")
    else:
        err = None
    if err is not None:
        err.model = used
        raise err
    try:
        data = response.json()
        if spec["format"] == "anthropic":
            text = "".join(part.get("text", "") for part in data["content"] if isinstance(part, dict))
            usage = {"in": (data.get("usage") or {}).get("input_tokens"), "out": (data.get("usage") or {}).get("output_tokens")}
        else:
            text = data["choices"][0]["message"]["content"]
            usage = {"in": (data.get("usage") or {}).get("prompt_tokens"), "out": (data.get("usage") or {}).get("completion_tokens")}
    except (ValueError, KeyError, IndexError, TypeError) as exc:
        raise LLMError("the provider returned an unexpected response", "config") from exc
    return {"text": str(text or "").strip(), "model": used, "status": status, "usage": usage}


def complete(db: Database, vault: Vault, system: str, user: str, client: httpx.Client | None = None,
             require_enabled: bool = True, purpose: str = "general", json_mode: bool = False,
             only_id: str | None = None) -> dict:
    """Ask the first available provider in the chain; on failure (bad key, quota, overload, outage) try the next.

    Returns {text, model, provider, provider_id, latency_ms}. Every attempt is recorded in llm_calls.
    Providers that just failed for a lasting reason are skipped during a short cool-down.
    """
    chain = get_chain(db)
    if only_id:
        chain = [e for e in chain if e["id"] == only_id]
    elif require_enabled:
        chain = [e for e in chain if e["enabled"]]
        if not chain:
            raise LLMError("AI is turned off. Enable a provider in Admin → AI & APIs.")
    if not chain:
        raise LLMError("no AI provider configured")
    cool = _cooldowns(db) if require_enabled and not only_id else {}
    ready = [e for e in chain if e["id"] not in cool]
    if not ready:
        soonest = min(chain, key=lambda e: cool[e["id"]]["until"])
        until = datetime.fromisoformat(cool[soonest["id"]]["until"].replace("Z", "+00:00")).astimezone().strftime("%H:%M")
        reasons = ", ".join(f"{e['id']} ({cool[e['id']]['reason']})" for e in chain)
        raise LLMError(f"all AI providers are paused after recent failures — {reasons}; next retry after {until}")
    own = client is None
    client = client or httpx.Client(timeout=TIMEOUT, follow_redirects=False)
    failures = []
    remember = require_enabled and not only_id
    try:
        for entry in ready:
            spec = PROVIDERS.get(entry["provider"])
            key = vault.get(key_name(entry["id"])) or ""
            started = time.perf_counter()
            if not spec or (spec["key"] and not key):
                failures.append(f"{entry['id']}: missing API key")
                continue
            skip = frozenset(_paused_models(cool, entry["id"])) if remember else frozenset()
            exhausted: list = []
            try:
                out = _call(entry, key, system, user, client, json_mode, skip, exhausted)
            except LLMError as exc:
                latency = round((time.perf_counter() - started) * 1000)
                _log(db, purpose, entry, getattr(exc, "model", entry["model"]), False, None, latency, {}, str(exc))
                if remember:
                    for model, wait in exhausted:
                        _cool(db, f"{entry['id']}|{model}", "quota", wait)
                    _cool(db, entry["id"], exc.kind, getattr(exc, "retry_after", None))
                failures.append(f"{spec['label']}: {exc}")
                continue
            latency = round((time.perf_counter() - started) * 1000)
            if remember:
                # Skip rate-limited models next time instead of spending a request on them.
                for model, wait in exhausted:
                    _cool(db, f"{entry['id']}|{model}", "quota", wait)
            _log(db, purpose, entry, out["model"], True, out["status"], latency, out["usage"])
            return {"text": out["text"], "model": out["model"], "provider": entry["provider"],
                    "provider_id": entry["id"], "latency_ms": latency}
    finally:
        if own:
            client.close()
    raise LLMError(failures[0] if len(failures) == 1 else "all AI providers failed — " + "; ".join(failures))


def list_models(db: Database, vault: Vault, entry_id: str, client: httpx.Client | None = None) -> dict:
    """Models the provider offers to this key (via its /models endpoint); chat-capable ones listed first."""
    entry = next((e for e in get_chain(db) if e["id"] == entry_id), None)
    if entry is None or entry["provider"] not in PROVIDERS:
        raise LLMError("unknown AI provider")
    spec, key = PROVIDERS[entry["provider"]], vault.get(key_name(entry_id)) or ""
    headers = ({"x-api-key": key, "anthropic-version": "2023-06-01"} if spec["format"] == "anthropic"
               else {"authorization": f"Bearer {key}"} if key else {})
    own = client is None
    client = client or httpx.Client(timeout=20, follow_redirects=False)
    try:
        r = client.get(f"{_check_base_url(entry['base_url'])}/models", headers=headers)
    except httpx.HTTPError as exc:
        raise LLMError(f"could not reach the model server ({exc.__class__.__name__})", "network") from exc
    finally:
        if own:
            client.close()
    if r.status_code in (401, 403):
        raise LLMError("the provider rejected the API key", "auth")
    if r.status_code >= 400:
        raise LLMError(f"the provider returned HTTP {r.status_code} for its model list", "config")
    try:
        ids = sorted({str(m.get("id") or "").removeprefix("models/") for m in r.json().get("data", []) if isinstance(m, dict)} - {""})
    except (ValueError, AttributeError) as exc:
        raise LLMError("the provider returned an unexpected model list", "config") from exc
    chat = [m for m in ids if not NON_CHAT.search(m)]
    return {"chat": chat[:200], "other": [m for m in ids if NON_CHAT.search(m)][:200]}


def probe_models(db: Database, vault: Vault, entry_id: str, models: list[str], client: httpx.Client | None = None) -> list[dict]:
    """Send a tiny request to each model (no fallbacks) and report which answer right now."""
    entry = next((e for e in get_chain(db) if e["id"] == entry_id), None)
    if entry is None or entry["provider"] not in PROVIDERS:
        raise LLMError("unknown AI provider")
    models = [m for m in dict.fromkeys(str(m).strip()[:120] for m in models) if m][:MAX_PROBE]
    if not models:
        raise LLMError("choose at least one model to check")
    key = vault.get(key_name(entry_id)) or ""
    own = client is None
    client = client or httpx.Client(timeout=30, follow_redirects=False)
    results = []
    try:
        for m in models:
            probe = {**entry, "model": m, "fallback_model": "", "auto_fallback": False, "max_tokens": 64}
            started = time.perf_counter()
            try:
                out = _call(probe, key, "Reply with the single word OK.", "Connection test.", client, False, retries=1)
                latency = round((time.perf_counter() - started) * 1000)
                _log(db, "model_probe", entry, m, True, out["status"], latency, out["usage"])
                results.append({"model": m, "ok": True, "latency_ms": latency, "reply": out["text"][:40]})
            except LLMError as exc:
                latency = round((time.perf_counter() - started) * 1000)
                _log(db, "model_probe", entry, m, False, None, latency, {}, str(exc))
                results.append({"model": m, "ok": False, "latency_ms": latency, "error": str(exc)[:200], "kind": exc.kind})
                if exc.kind == "auth":
                    break  # the key itself is wrong; every other model would fail the same way
    finally:
        if own:
            client.close()
    return results


def complete_json(db: Database, vault: Vault, system: str, user: str, purpose: str) -> tuple[dict, dict]:
    """Ask for a JSON object; tolerate code fences. Raises LLMError when no valid object comes back."""
    out = complete(db, vault, system, user, purpose=purpose, json_mode=True)
    text = re.sub(r"^```(?:json)?\s*|\s*```$", "", out["text"].strip())
    start, end = text.find("{"), text.rfind("}")
    try:
        data = json.loads(text[start:end + 1]) if start >= 0 else None
    except ValueError:
        data = None
    if not isinstance(data, dict):
        raise LLMError("the AI did not return valid JSON")
    return data, out


def usage_summary(db: Database) -> dict:
    since = (datetime.now(timezone.utc) - timedelta(days=1)).strftime("%Y-%m-%dT%H:%M:%SZ")
    return {
        "last_24h": db.query("SELECT provider_id, provider, COUNT(*) calls, SUM(ok) ok, ROUND(AVG(latency_ms)) avg_ms, "
                             "SUM(COALESCE(input_tokens,0)) input_tokens, SUM(COALESCE(output_tokens,0)) output_tokens "
                             "FROM llm_calls WHERE at>=? GROUP BY provider_id, provider ORDER BY calls DESC", (since,)),
        "by_purpose": db.query("SELECT purpose, COUNT(*) calls, SUM(ok) ok FROM llm_calls WHERE at>=? GROUP BY purpose "
                               "ORDER BY calls DESC", (since,)),
        "recent": db.query("SELECT at, purpose, provider_id, model, ok, latency_ms, input_tokens, output_tokens, error "
                           "FROM llm_calls ORDER BY id DESC LIMIT 40"),
    }
