# Email setup (Gmail, Outlook / Microsoft 365, any IMAP mailbox)

There are two ways to sign in. Use whichever works for your account; both give **full access** (read, search, reply, draft, send, organise). Sending always needs your confirmation; the AI only drafts.

## Option 1: App password (IMAP/SMTP) — no app registration

On **Email**, use **Sign in with an app password**. Enter the address and an app password; CareerOS logs in to the mail server to check it, then stores it encrypted in the Vault only. It is never written to the audit log, logs or API responses, and is sent nowhere except your mail server.

| Mailbox | IMAP | SMTP | Notes |
| --- | --- | --- | --- |
| Gmail | `imap.gmail.com:993` | `smtp.gmail.com:465` | Needs 2-Step Verification. Create the 16-character code at <https://myaccount.google.com/apppasswords>. Spaces are ignored. |
| Outlook / Microsoft 365 | `outlook.office365.com:993` | `smtp.office365.com:587` (STARTTLS) | Microsoft has disabled basic (password) authentication for most personal and work accounts; the login will usually be refused. Use OAuth (option 2) if so. |
| Other IMAP | your host, port 993 (or 1024+) | same host (or `imap.`→`smtp.`), port 465 or 587 | Optional SMTP host/port fields. |

Safety rules: TLS only with certificate verification; host names are validated; hosts that resolve to loopback, private, link-local or otherwise non-public addresses are refused; at most 10 sign-in attempts per 10 minutes. `POST /api/mail/{gmail|microsoft|imap}/imap/connect` (operator) takes `{email, password, host?, port?, smtp_host?, smtp_port?}` and returns `{ok, provider, account, method: "imap"}`. `GET /api/mail/status` rows carry `method` (`oauth` or `imap`) and `account`.

Limits: message ids look like `inbox:<uidvalidity>:<uid>` and change when a message moves; there are no conversation threads; search is plain ASCII `TEXT` search; Archive uses the server's Archive folder (for Gmail, removing the message from the Inbox); sent mail is saved by Gmail/Outlook automatically but not by other servers; a revoked app password shows as a rejected login and needs reconnecting.

## Option 2: OAuth (authorization code + PKCE)

OAuth needs a one-time app registration. The Email page shows a step-by-step card with the exact redirect URIs (copy buttons) and a form that saves the client ID (and, for Google, the client secret) — the admin account can do this in the page; other roles are told to ask the admin. The first account created on this computer is the admin.

- **Google:** Web application (or Desktop) OAuth client, Gmail API enabled, scope `https://www.googleapis.com/auth/gmail.modify` (read, compose, send, labels, trash; no permanent delete). Metadata mode uses `gmail.metadata`. The Google OAuth client secret is required for token exchange and refresh even with PKCE; it is stored encrypted in the Vault as `mail:client_secret:gmail` and sent only to Google's token endpoint.
- **Microsoft:** public-client app with delegated `Mail.ReadWrite`, `Mail.Send` and `offline_access`. Metadata mode uses `Mail.ReadBasic`.
- Redirect URIs: `http://127.0.0.1:8765/api/mail/oauth/gmail/callback` and `.../microsoft/callback`. If you change the port, update both registrations and `CAREEROS_MAIL_REDIRECT_BASE`.

Client IDs can also be saved in **AI & APIs → Email sign-in**, or set via `CAREEROS_GOOGLE_CLIENT_ID` / `CAREEROS_MICROSOFT_CLIENT_ID`. Never paste secrets into chat.

## Using it

Existing read-only OAuth connections show **Upgrade to full access**. If the provider reports an expired or revoked grant, CareerOS marks the mailbox as requiring reconnect and offers a **Reconnect** button. Message bodies are shown as plain text and are not stored in the CareerOS database. Disconnect removes the local credential; revoke consent (OAuth) or the app password in your account to invalidate it at the provider.

## Limits

Credentials are in the local encrypted Vault (key protected by filesystem permissions, not DPAPI). Google may require test users or verification for these sensitive scopes. Live provider sign-in (OAuth and IMAP) has not been verified against real accounts by this project; the IMAP code is tested with fake `imaplib`/`smtplib` objects only.
