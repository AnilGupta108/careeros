# Optional cloud integrations

All integrations are disabled by default and configured from **Admin → Cloud**. Provider credentials are stored write-only in the local encrypted Vault; API reads expose only non-secret configuration and whether a credential exists. Enabling a provider is an explicit administrator action. There is a global kill switch that disables all providers and clears their individual enable flags. Read pricing pages and confirm account billing/quotas before enabling anything; plan terms change and this implementation does not inspect invoices or enforce a spending cap.

The **B** label means the provider publishes a free tier/allowance, not that usage is guaranteed free. Pricing/risk notes below are indicative; verify manually in the provider dashboard (UI note: “last checked: not verified”). Card requirements and provider-specific quotas have not been verified against a live account. No paid integration is enabled automatically.

## Cloudflare R2 (object storage)

1. In the Cloudflare dashboard, open **R2 Object Storage → Overview → Create bucket**. Choose a bucket name and Standard storage class; do not enable public access.
2. Open **R2 → Manage R2 API Tokens → Create API token** (labels may vary). Scope it to this bucket with object read/write permissions; copy the Access Key ID and Secret Access Key once.
3. In CareerOS Admin → Cloud, enter the Cloudflare account ID, bucket, access key ID, and secret. Save, run **Check health**, then explicitly enable R2.
4. Local backups remain the primary copy. Once R2 is enabled, `careeros backup` and Admin → Backups create the local backup first and then attempt a best-effort upload. A failed upload does not remove or alter the local file. **Upload latest backup to R2** is a separate confirmation-gated action. Objects use `backups/<filename>`; server-side S3-compatible requests are used, not public or presigned URLs.

Published Standard allowance: 10 GB-month storage, 1 million Class A and 10 million Class B operations per month; internet egress is listed as free. Above included allowances, published storage/operation rates may apply. Infrequent Access pricing differs. Billing-account requirements: verify manually. Pricing: <https://developers.cloudflare.com/r2/pricing/>.

**Backup confidentiality:** SQLite backup files are not encrypted as a whole. They include candidate/job/application data and encrypted Vault ciphertext. The separate local Vault encryption key is not inside the database backup; protect both the backup and key file. R2 server-side encryption does not change this application's backup-file encryption status.

## Resend (email)

1. In Resend, open **Domains → Add Domain**, add a domain you control, and publish the DNS records Resend provides. Wait for the dashboard to show the domain verified.
2. Open **API Keys → Create API Key**. Use a key with `domains:read` and email-send permissions (or full access if the dashboard does not expose both scopes); scope it to the verified domain where possible. Copy the key once.
3. In CareerOS, enter the API key and the matching verified `from` address, save, check health, and explicitly enable Resend.
4. CareerOS does not currently route password-reset or notification messages through Resend. The only outbound email here is **Send test email**, which requires a second confirmation and sends to the address entered by the administrator.

The official pricing page lists 3,000 emails/month on Free. Free-plan daily/domain limits and card requirements must be checked in the account. Paid-plan transactional overages can incur charges when enabled; exceeding Free limits may block sends unless the account is upgraded/overages configured. Pricing: <https://resend.com/pricing>.

## Sentry (error monitoring)

1. In Sentry, create an organization/project for **Python** and open **Project Settings → Client Keys (DSN)** (sometimes under SDK Setup).
2. Copy the project DSN and enter it in CareerOS. Save and run **Check health**; by design this validates the DSN shape locally and sends no event.
3. Explicitly enable Sentry to permit best-effort exception event reporting. Use **Send test event** only when desired; it requires confirmation.

No Sentry SDK is installed. Unhandled FastAPI exceptions are sent through the HTTP envelope endpoint only while enabled. The event contains the exception class and a fixed generic message only; raw exception text, request bodies, headers, and stack locals are omitted. For direct event formatting, text is bounded and scrubbed for emails, phone numbers, IPs, URLs, bearer tokens, and common secret fields. The pricing page lists 5,000 errors and 5 million spans for the Developer free plan; other data categories have separate quotas. Events over quota may be dropped/rejected. Card requirements and this workspace's quota settings are not verified; check Sentry's current plan/project quota settings. Pricing: <https://sentry.io/pricing/>.

## Supabase (connectivity check and optional sign-in)

1. In Supabase, select or create a project. In **Project Settings → API**, copy the Project URL and the anon/public key (new dashboard terminology may label this key differently).
2. Enter both in CareerOS, save, and run **Check health**. The check makes a GET to `/rest/v1/` with the anon key. Do not enter a `service_role` key.

Supabase stores no CareerOS application data. **Supabase/Postgres migration and query integration are not implemented** and are not planned (SQLite stays; see [DECISIONS.md](DECISIONS.md)). The pricing page listed 500 MB database, 5 GB egress, 5 GB cached egress, 1 GB storage, and at most 2 active free projects; free projects pause after one week inactive (check provider pricing page; may be out of date). Card requirements and this project's actual usage are not verified; paid upgrades/add-ons can cost money. Pricing: <https://supabase.com/pricing/>.

### Supabase sign-in

- **What it does:** while the Supabase provider is enabled, `GET /api/login/options` tells the login page to show a Supabase email/password form. `POST /api/login/supabase` sends the credentials to `<project>/auth/v1/token?grant_type=password` with the anon key, requires `email_confirmed_at`, maps the email to a local account, and issues the normal CareerOS session cookie. The Supabase password and Supabase tokens are not stored.
- **Provisioning:** emails in the admin-email list are created as, or promoted to, `admin`. Other emails get a new `viewer` (read-only) account only if self sign-up is allowed; existing local accounts keep their role. Self sign-up (`POST /api/signup/supabase` → `/auth/v1/signup`) defaults to **on** when Supabase is enabled; Supabase sends its own confirmation email.
- **Settings:** Admin → Cloud → Supabase card → **Supabase sign-in (Auth)**: *Allow self sign-up*, *admin emails*, *Save access rules* (`PUT /api/admin/cloud/supabase-access`, admin-only, audited), and *Test Supabase sign-in* (`POST /api/admin/cloud/supabase-auth-test`, does not create a session).
- **Fallback:** local username/password login is unchanged and reachable via **Use a local account instead**.
- **Secrets:** enter the anon key only in the CareerOS Cloud page (it goes to the Vault); never paste keys or passwords in chat, files, or Git.
- **Not verified:** tests use mocked Supabase responses (`tests/test_cloud.py`). No live Supabase project, confirmation email, or rate limit has been exercised. Supabase's built-in auth email sender has low free-plan limits (check provider pricing page; may be out of date).

## Supabase Storage (S3-compatible backup target)

1. In Supabase, open **Storage**, create a **private** bucket, then open the Storage S3 settings and create an S3 access key. Note the S3 endpoint (`https://<ref>.storage.supabase.co/storage/v1/s3`) and region.
2. In CareerOS Admin → Cloud → **Supabase Storage**, enter endpoint, region, bucket, access key ID and secret. Save, **Check health** (a signed `ListObjectsV2` with `max-keys=1`), then explicitly enable.
3. Uploads use AWS SigV4-signed, path-style requests to `backups/<filename>`. Behaviour matches R2: the local backup is created first; an automatic upload after a local backup is best effort, and the manual **Upload latest backup to offsite storage** action requires confirmation. If both R2 and Supabase Storage are enabled, R2 is used.

- **Validation:** the endpoint must be `https` on `*.supabase.co` or `*.supabase.com` without credentials, query, or fragment; bucket and region names are pattern-checked.
- **Secrets:** S3 keys are write-only Vault entries; enter them only in the app UI, never in chat.
- **Free tier (check provider pricing page; may be out of date):** about 1 GB file storage, 5 GB egress, a per-file limit of roughly 50 MB, and projects pause after one week of inactivity (uploads then fail). Backups larger than the per-file limit will fail.
- **Confidentiality:** the same caveat as R2 applies — backup files are not encrypted as a whole.
- **Not verified:** covered by mocked tests plus published SigV4 test vectors; no live upload, download, or quota behaviour has been confirmed.

## What is and is not verified

- Automated tests use mocked HTTP clients. They do not establish provider account access, DNS verification, delivery, upload durability, quota behavior, or charges.
- The provider registry presents actual health-check response success/failure and timestamps; no usage estimate is synthesized. Until a provider API returns a trustworthy usage value, the UI says **manual quota verification required**.
- The Deployment status card reports runtime facts (version, process uptime, DB file size, worker health, secure-cookie environment setting, redirect-base scheme, and local backup metadata). It is not deployment history or a cloud-hosting detector.
- Local backup files are not encrypted as a whole. External email, Sentry test events, and manual R2 uploads require explicit confirmation. Backups initiated locally upload automatically only if R2 or Supabase Storage has already been explicitly enabled.
