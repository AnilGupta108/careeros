# Changelog

## 2026-12-27

- Optional two-step verification (TOTP, RFC 6238): authenticator-app codes (6 digits, 30 s, SHA-1, ±1 step), implemented with the Python standard library only (`src/careeros/mfa.py`, no new dependency). Turn on from **Settings → Two-step verification** (password, then type the key or open the `otpauth://` link in the app, then confirm a code). 10 single-use recovery codes (`XXXXX-XXXXX`) are shown once; only salted HMAC-SHA256 hashes are stored. The key is Vault-encrypted at rest and never returned after enrolment. Codes are replay-protected per user. Both local and Supabase sign-in ask for the code through a 5-minute, 5-attempt, httpOnly challenge cookie before a session is created; accounts without 2FA sign in exactly as before. Bad codes count toward the existing 5-failure / 15-minute lockout, plus a per-IP limit on the code step. Admins can reset another user's 2FA (Users page); `python -m careeros reset-2fa <username>` resets it from the local machine. Migration 7 adds the columns/tables. Tested with pytest and a browser check using a stdlib code generator; not tested with a real authenticator app.
- Supabase sign-in (optional, off by default): when the Supabase card is enabled, the login page offers email/password sign-in verified against Supabase Auth (`/auth/v1/token`); unconfirmed emails are refused. Optional self sign-up (`/api/signup/supabase`, Supabase sends its own confirmation email) creates a local **Viewer** account on first sign-in; emails in the admin-email list are provisioned or promoted to **admin**. Access rules are admin-only and audited. "Use a local account instead" keeps local username/password login as the fallback. See [CLOUDGUIDE.md](CLOUDGUIDE.md#1e-supabase-sign-in-optional). Mock-tested only; no live Supabase project was exercised.
- Supabase Storage backup target: optional S3-compatible (SigV4, path-style) upload of local database backups to a Supabase Storage bucket, using the same confirmation-gated "upload latest backup" action and best-effort post-backup upload as R2. If both are enabled, R2 is used first. Endpoint must be `https://<ref>.storage.supabase.co/storage/v1/s3` (or `.supabase.com`). Mock-tested only.
- Cloud page: per-provider health dots/pills from the last recorded health check (no synthesized status).
- UI redesign: new design system (tokens, light/dark themes, motion with reduced-motion support), app shell (sidebar, top bar, user menu), Command Center (home), Job Hunt, Email and Cloud pages, `Ctrl K` / `⌘K` command palette, persisted dark mode. See [DESIGN_SYSTEM.md](DESIGN_SYSTEM.md).
- Bundled fonts: Geist and Geist Mono variable WOFF2 (latin + latin-ext, 79,824 bytes total, SIL OFL 1.1) served from `/static/fonts/`; no runtime CDN. `.woff2` is registered as `font/woff2` for Python < 3.13. Licences and provenance in `src/careeros/static/fonts/`.
- Tests: 216 passed (2026-12-27, before two-step verification); 235 passed after it.

## 2026-12-23

- Cloud & costs: optional, disabled-by-default Cloudflare R2, Resend, Sentry, and Supabase connectivity integrations with admin-only controls, Vault-backed credentials, provider health checks, confirmation-gated sends/uploads, a global kill switch, and factual deployment status. Pricing/quotas and all live provider actions remain unverified; Supabase/Postgres migration is not implemented. See `CLOUD_INTEGRATIONS.md`.
- Email: full read/write (Gmail `gmail.modify`, Microsoft `Mail.ReadWrite` + `Mail.Send`) with folders, search, reading, AI reply/compose/triage, bulk actions; sends require confirmation. Supersedes the metadata-only decision at the user's request.
- GitHub (device-flow or token) and LinkedIn (OpenID sign-in + Share on LinkedIn posting) connectors, AI optimisers and an AI action assistant per platform. LinkedIn profile edits are copy-paste only (no API). See `CONNECTORS_SETUP.md`.
- Outreach (Apollo/11x-inspired): contact book, sequences, AI SDR drafts, approval-gated sends, reply/bounce tracking, follow-ups, daily cap.
- Enrichment (Clay-inspired): waterfall email finder (local, public pages, patterns, optional Apollo API), MX verifier, evidence-quoting research agent.
- AI Copilot (Jobright-inspired) chat with read-only tools and live evidence-checked resume tailoring; Live status dashboard (Sonara-inspired).
- Tests: 164 passing. Live provider flows (Gmail, Outlook, GitHub, LinkedIn, Apollo) are unverified.

## 2026-12-22

- AI: multiple fallback models per provider, per-model quota pauses, auto-fallback to provider lite models, provider 429 reasons surfaced, model list/probe tools and "Resume paused" in Admin â†’ AI. Primary Gemini re-enabled with lite fallbacks (live-verified).
- Live sync every 30 s with parallel source refresh; keyword aggregators keep their provider-term intervals.
- Worker pool (`CAREEROS_WORKERS`, default 3 general workers + 1 live-sync/scheduler worker).
- UI: live status pill and sync drawer, quiet auto-refresh, Jobs source/new-since/sort filters and "new" tags, Command-center live/AI card, Queue workers card.
- `careeros serve` now exits with a clear message when the port is already in use (or CareerOS is already running) instead of a raw socket error.

## 2026-12-20

- Started CareerOS Phase 0 in an empty workspace.
- Recorded initial environment checks, repository URL/root-metadata findings, provisional architecture, requirement traceability, and known gaps.
- Added an initial 13-resource integration research tranche; all records remain partial and no provider is enabled.
- No application code, external integrations, or third-party source code added.

