# Integration security assessment

**Status:** Threat checklist only; no integration is enabled.

| Threat | Required control |
|---|---|
| Leaked API/OAuth credential | Encrypt at rest, mask in UI, rotate, least privilege, redact logs/prompts/exports |
| SSRF or malicious provider URL | Allowlist trusted destinations, validate DNS/IP and redirects, block private/link-local ranges |
| Prompt injection from job/email/site content | Treat as data; isolate instructions; no secrets or policy tools exposed to model |
| Duplicate write on retry | Stable idempotency key, persist intent/outcome, human review if response is uncertain |
| Provider throttling or outage | Endpoint-specific quotas, backoff with jitter, circuit breaker, visible degraded state |
| Excessive personal-data retention | Minimize fields, define retention/deletion, restrict access and protect backups |
| Browser misuse | Adapter allowlist, visible session, pause/cancel/manual takeover, no anti-bot bypass |
| Untrusted resource catalogue item | Metadata only; never execute discovered code or auto-enable integrations |

Run per-provider threat and permission review before enabling write operations.
