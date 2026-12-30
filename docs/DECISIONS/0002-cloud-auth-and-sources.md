# ADR 0002: Cloud, authentication and job-source choices (Dec 2026)

- **Status:** Accepted (user-directed; recorded 2026-12-27)
- **Date:** 2026-12-27

## Context

Optional cloud integrations (Supabase, Cloudflare R2, Resend, Sentry) and Supabase sign-in were added in December 2026. The user wants free, local-first operation without payment cards, and the project rules forbid bypassing provider terms or access controls. These decisions record what was chosen and what was rejected.

## Decisions

1. **SQLite stays the system of record.** No migration to Supabase Postgres. Supabase is used only for an optional health check, optional sign-in, and an optional backup bucket.
   - Consequence: single-host data; offsite safety comes from backups, not replication. The 8 GB Windows profile needs no extra service.
2. **Local authentication is kept as the fallback.** Supabase sign-in is optional and off by default; the local username/password login remains available ("Use a local account instead") so an outage, paused free project, or misconfiguration cannot lock the admin out.
   - Consequence: two account sources. Supabase users are mapped to local accounts by email; self sign-ups get the read-only Viewer role, listed admin emails get admin.
3. **Cloudflare R2 is not used for this deployment.** Activating R2 asked for a billing/payment form. The R2 adapter remains in the code (off by default), but backups go to **Supabase Storage** (S3-compatible, free plan; card requirement not verified) or stay as manual/local backups.
   - Consequence: Supabase free-plan limits (about 1 GB storage, roughly 50 MB per file, pause after inactivity; check provider pricing page; may be out of date) bound offsite backups.
4. **WhatsApp OTP (e.g. OpenWA-based OTP) is not adopted.** Unofficial WhatsApp Web automation risks account bans and breaches WhatsApp terms; the official WhatsApp Business API is paid per conversation. Instead, **TOTP** (RFC 6238 authenticator apps, free and offline) is the planned second factor.
   - Status: built 2026-12-27; see ADR 0003.
5. **Scraping LinkedIn, Indeed, Glassdoor (e.g. via JobSpy) is not adopted.** Their terms prohibit automated scraping; CareerOS uses official ATS APIs (Greenhouse, Lever, Ashby, etc.), keyless aggregator APIs within their published terms, user-pasted links/descriptions, and keyed APIs (Adzuna, Startup Jobs).
   - Consequence: lower coverage of those boards; users can still import a job by pasting its link or description.

## Alternatives considered

- Supabase Postgres as the main database: rejected (adds a network dependency and free-project pausing to every request; migration effort without a concrete requirement).
- Supabase-only login: rejected (lock-out risk when the free project pauses).
- R2 with a card on file: rejected by the user.
- SMS OTP: not chosen (per-message cost, extra provider).
