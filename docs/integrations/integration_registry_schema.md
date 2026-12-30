# Integration registry schema

**Status:** Conceptual proposal only; no migrations or Admin UI exist.

Use separate records for reusable provider definitions and workspace-specific configuration:

- `provider_definition`: stable provider ID, name, category, resource type, official/docs/repository URLs, supported capability declaration, source verification date, license and provenance status.
- `integration_instance`: workspace, provider definition, enabled state, priority, validated non-secret settings, health state, last-tested time, feature flags.
- `integration_credential`: workspace/provider, secret kind, encrypted value, key version, OAuth scopes, expiry, rotation metadata. Never expose stored values to clients.
- `integration_health_event`: timestamped status/error class/latency; redact request/response secrets and candidate data.
- `integration_execution`: correlation ID, capability, idempotency key, start/end, outcome, retries, provider request ID, redacted error.
- `integration_capability`: discovery/read/draft/fill/upload/submit/verify scopes, per-provider and per-account limits, required approvals, policy notes.

All records are workspace-scoped where appropriate. Credentials must use envelope encryption or an OS-backed secret store with documented key recovery; no plaintext fallback. Provider catalogue data is not executable code. Every configuration change and test-connection attempt is audited.
