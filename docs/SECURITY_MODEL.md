# Security and privacy model

**Status:** Design requirements remain in progress. The read-only mailbox slice has focused automated tests; broader threat-model, authorization, and failure-path review remains incomplete. This is not a security certification.

## Data classification

- **Secrets:** API credentials, OAuth tokens, session keys. Never place in prompts, source, client bundles, logs, or diagnostics.
- **Sensitive candidate data:** resumes, contact information, employment history, work authorization, application answers, email, and interview content.
- **External untrusted content:** job posts, company pages, repository contents, email, uploaded files, and provider responses.
- **Operational data:** audit events, task state, provider health, and aggregate analytics.

## Trust boundaries and controls

1. UI/API boundary: authenticate, authorize every operation, validate inputs, use CSRF-safe sessions, strict CORS, and rate limits.
2. File boundary: allowlist formats, enforce size limits, inspect content rather than trusting filenames, isolate parsing, block path traversal, and avoid executing uploads.
3. Provider boundary: explicit scopes, encrypted credentials, masked reads, timeout/rate limits, redaction, and auditable actions.
4. AI boundary: treat retrieved content as data; do not grant models policy/configuration/secret access; use schema-constrained outputs and deterministic validation.
5. Browser boundary: one isolated profile per workflow; no CAPTCHA/MFA/anti-bot bypass; pause for legal/sensitive/uncertain decisions.
6. Workspace boundary: derive scope from server-side identity, enforce tenant filters centrally and test cross-workspace access.
7. Storage/backup boundary: protect documents and credential keys, minimize retention, and test restore confidentiality.

## High-impact action policy

Application submission, email sending, account changes, and data deletion require explicit authorization, idempotency protection, audit evidence, and truthful outcome states. Default mode is approval-required. An accepted API request or button click is not proof of delivery/submission.

## Threats to test

Prompt injection, SSRF, unsafe redirects, malicious documents, credential leakage, duplicate external actions, race conditions, path traversal, XSS, SQL injection, workspace leakage, expired/replayed OAuth tokens, rate-limit handling, and uncertain submission outcomes.

## Security acceptance

No claim of compliance or security completion until threat-model review, dependency/secret scans, authorization tests, upload tests, prompt-injection tests, and failure-path tests are run and recorded.

The mailbox OAuth callback query is redacted from Uvicorn access logs. Mail tokens use the existing encrypted Vault, whose key protection relies on filesystem permissions rather than Windows DPAPI; this remains a documented limitation.

## Optional two-step verification (TOTP)

- Per-user, off by default. RFC 6238 (SHA-1, 6 digits, 30 s, ±1 step), standard library only; constant-time comparison; the last accepted step is stored so a code cannot be replayed.
- The TOTP key is encrypted with the Vault key and is never returned by the API after the enrolment response. Recovery codes are single-use and stored only as salted HMAC-SHA256 hashes with a Vault-derived pepper. The 2FA tables are hidden from the Data browser.
- Sign-in (local or Supabase) for a 2FA user creates no session after the password step. It sets a random, server-stored challenge in an httpOnly, `SameSite=Strict` cookie scoped to `/api/login/totp`, valid 5 minutes and 5 attempts, single use. Errors are generic ("invalid code"; "sign-in step expired").
- Wrong codes increment the existing failed-login counter (5 → 15-minute lock); the code step also has a per-IP limit. Enrol/disable need re-authentication (password; for Supabase-linked emails, a live Supabase password check); disable also needs a code; new recovery codes need an app code. All changes are audited (`2fa.*`, `login.2fa_required`).
- Recovery: recovery codes, admin reset (audited `2fa.admin_reset`), or the local CLI `reset-2fa` (audited `2fa.cli_reset`; host access is the trust boundary).
- Not phishing-resistant. Database backups hold the TOTP key only in encrypted form; restoring them on another machine without the same `secret.key` makes 2FA unusable for affected users until it is reset (for example with `reset-2fa`).
