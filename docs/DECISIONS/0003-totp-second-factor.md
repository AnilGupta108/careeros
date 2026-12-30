# ADR 0003: Optional TOTP second factor (Dec 2026)

- **Status:** Accepted (user-directed; recorded 2026-12-27)
- **Date:** 2026-12-27

## Context

ADR 0002 rejected WhatsApp OTP (unofficial-protocol ban risk; the official API is paid) and named TOTP as the planned second factor. The project must stay free, local-first and avoid new dependencies without a concrete need.

## Decisions

1. **TOTP (RFC 6238) with authenticator apps.** Optional per user, off by default. Free and works offline.
2. **Standard-library implementation** (`hmac`, `hashlib`, `struct`, `base64`, `secrets`) in `src/careeros/mfa.py`. Tested against the RFC 4226 and RFC 6238 Appendix B (SHA-1) vectors. No `pyotp`/QR dependency.
3. **SHA-1, 6 digits, 30-second step, ±1 step window.** SHA-1 is what Google Authenticator and most apps support reliably; HMAC-SHA-1 is not affected by SHA-1 collision attacks in the way signatures are. Constant-time comparison; the last accepted step is stored per user so a code cannot be reused.
4. **Secret storage.** The base32 key is encrypted with the existing Vault key (`secret.key`) and never returned by any API after enrolment. Recovery codes (10, `XXXXX-XXXXX`, unambiguous alphabet) are stored as salted HMAC-SHA256 hashes keyed with a pepper derived from the Vault key, and shown once.
5. **Login challenge.** After the password (local) or Supabase check succeeds for a 2FA user, no session is created. A random, server-stored, 5-minute, 5-attempt challenge is set as an httpOnly `SameSite=Strict` cookie scoped to `/api/login/totp`; it grants no API access. Bad codes share the existing failed-login counter (5 → 15-minute lock) and a per-IP limit applies to the code step.
6. **Supabase accounts.** Their local password is random, so re-authentication for enrol/disable accepts the local password or, when Supabase sign-in is enabled and the username is an email, a live Supabase password check for that same email. Supabase's own MFA is not used.
7. **Recovery from a lost device.** Recovery codes; an admin can reset another user's 2FA (audited); if the only admin loses both device and codes, `python -m careeros reset-2fa <username>` on the host resets it. Local machine access is the trust boundary, as for `backup`/`restore`.

## Alternatives considered

- WhatsApp/SMS OTP: rejected (ADR 0002; cost, terms, SIM-swap risk).
- `pyotp` + a QR library: rejected (new dependencies; the key can be typed in or opened as an `otpauth://` link).
- WebAuthn/passkeys: phishing-resistant but much larger scope; not built.
- Supabase Auth MFA: would only cover Supabase users and add a network dependency to every second-factor check.

## Consequences

- TOTP is not phishing-resistant: a relaying phishing site can capture a live code.
- No QR code is shown, so mobile setup means typing the key or opening the link on the phone.
- Not tested with a real authenticator app at the time of writing; codes in tests and the browser check came from the project's own stdlib generator.
