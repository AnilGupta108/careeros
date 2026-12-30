# Decision log

See [`DECISIONS/0001-phase0-scope.md`](DECISIONS/0001-phase0-scope.md).

## 2026-12-27 — cloud, authentication and job sources

Full record: [`DECISIONS/0002-cloud-auth-and-sources.md`](DECISIONS/0002-cloud-auth-and-sources.md).

- SQLite stays the system of record; no Supabase Postgres migration.
- Local username/password login is kept as the fallback when Supabase sign-in is enabled.
- Cloudflare R2 is not used (activation asked for a billing form); backups go to Supabase Storage or stay manual/local.
- WhatsApp OTP (OpenWA-style) is not adopted: unofficial-protocol ban risk, and the official API is paid. Free offline TOTP was chosen instead and is now built (see below).
- Scraping LinkedIn/Indeed/Glassdoor (e.g. JobSpy) is not adopted because of provider terms.

## 2026-12-27 — two-step verification (TOTP)

Full record: [`DECISIONS/0003-totp-second-factor.md`](DECISIONS/0003-totp-second-factor.md).

- TOTP (RFC 6238) authenticator apps, not WhatsApp/SMS OTP: free, offline, no provider terms risk.
- Implemented with the Python standard library (no new dependency); SHA-1, 6 digits, 30 s for widest app compatibility.
- Recovery: single-use recovery codes, admin reset, and a local CLI `reset-2fa` command.

Decisions are provisional until marked accepted. Material changes must include context, options, consequences, and evidence.
