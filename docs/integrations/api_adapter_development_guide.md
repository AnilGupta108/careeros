# API adapter development guide

Before implementing an adapter:

1. Verify official docs, endpoint availability, auth, scopes, quotas, pricing, data/retention terms, and license.
2. Record capability boundaries (read, draft, write, submit, verify) independently.
3. Define typed provider DTOs and normalized internal records with provenance.
4. Validate URLs and redirects; use timeouts, retry/backoff with jitter, and provider-specific rate limits.
5. Redact secrets and personal data from logs and exceptions.
6. Make retries idempotent for external writes; preserve uncertain outcomes for review.
7. Add contract tests with synthetic fixtures, failure/rate-limit tests, and an authorized sandbox test where available.
8. Document Windows/local resource needs and disable by default until the Admin configuration is complete.

Do not execute code from a discovered repository or generate an adapter from an OpenAPI document and enable it without human review.
