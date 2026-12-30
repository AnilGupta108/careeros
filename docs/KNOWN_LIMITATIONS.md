# Known limitations

_Updated 2026-12-27. Earlier items stating that no application, runtime or tests existed are obsolete: the vertical slice runs locally and `pytest tests -q` passed 235 tests on 2026-12-27 (see [IMPLEMENTATION_STATUS.md](IMPLEMENTATION_STATUS.md))._

## Deployment and operations

- The workspace is not a Git repository.
- The Docker image (`Dockerfile`, `deploy/docker-compose.yml`) has not been built or run on this machine.
- The Oracle Cloud free-tier deployment ([DEPLOY_FREE.md](DEPLOY_FREE.md), `deploy/`) is written but untested; nothing is deployed.
- The 8 GB Windows installation target has not been tested; measurements describe the current 32 GB host only.
- No load test or security scan has been run. Local backup files are not encrypted as a whole.

## Cloud integrations

- Live delivery/behaviour is unconfirmed for Supabase sign-in, Supabase Storage uploads, Resend email, Sentry events and Cloudflare R2; all are covered only by tests with mocked HTTP.
- Free-tier figures shown in the Cloud page and docs were recorded at an earlier date and not re-checked; they may be stale (check provider pricing page). Card requirements were not verified.
- Supabase self sign-up defaults to **on** once Supabase is enabled, so anyone able to register in the linked Supabase project gets read-only (Viewer) access unless an admin turns it off.
- The Supabase provider card's catalogue text in `cloud.py` still says "Connectivity/REST health check only"; it does not mention the sign-in feature.
- Supabase Storage free-plan per-file limit (roughly 50 MB) may be smaller than a grown database backup; uploads would then fail (local backup unaffected).
- Supabase-side MFA is not used; CareerOS's own TOTP step applies after Supabase sign-in.

## Two-step verification (TOTP)

- Not tested with a real authenticator app (Google/Microsoft Authenticator, Aegis, 2FAS, Bitwarden). Tests and the browser check used the project's own stdlib code generator.
- No QR code: the key must be typed into the app or the `otpauth://` link opened on the device that has the app.
- SHA-1 TOTP is used for app compatibility. TOTP is not phishing-resistant: a relaying phishing site can capture a live code.
- If the only admin loses both the phone and the recovery codes, recovery needs local access: `python -m careeros reset-2fa <username>`.
- Wrong codes on the Settings 2FA actions count toward the same lockout as wrong sign-in passwords (5 failures → 15 minutes), so a signed-in user can lock their own next sign-in.
- The per-IP limit on the code step is held in memory and resets when CareerOS restarts. Turning 2FA on does not sign out existing sessions.
- The Settings page (where the 2FA card lives) is reached from the sidebar Admin group; for non-admins the user menu links to Profile, not Settings.

## UI

- Changing the URL hash in the address bar, or using browser back/forward, does not switch pages until reload: the hash is read only at start-up (`pages.js`, boot `go(location.hash…)`) and there is no global `hashchange` handler (only the Live status page listens, to stop its timer). Determined by code reading; not reproduced in a browser.
- Only login, `#home`, `#hunt`, `#mail` and `#cloud` were visually checked after the redesign (throwaway test data, 1440/1024/768 px, light and dark). Other pages were restyled by the shared theme only.
- The connected-mailbox UI (real message list and reader) has not been visually verified; no live Gmail/Outlook/IMAP account was connected.
- No automated accessibility audit; toast notifications are not announced to screen readers.
- `.woff2` MIME registration for Python < 3.13 is in place but was only exercised on Python 3.14.

## Research and provenance (Phase 0)

- Phase 0 licence/security audit is incomplete, so no third-party repository code has been copied or adapted. Root licences were reviewed for 113 of 177 available repositories; the rest are uncleared.
- Two candidate URLs returned HTTP 404: `abdulrbasit/job-hunter` and `romprod/application-tracker`. This does not establish whether either was renamed or moved.
- The referenced 245-resource catalogue was not attached; the resource catalogue remains partial and short of the 200+ target.
- Architecture and integration recommendations are provisional.
- Live provider flows for Gmail, Outlook, GitHub, LinkedIn and Apollo remain unverified.
