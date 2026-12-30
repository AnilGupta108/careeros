# CareerOS Cloud Guide (click-by-click)

This guide covers the optional cloud services on the **Cloud** page of CareerOS: Supabase (health check and optional sign-in), Supabase Storage, Cloudflare R2, Resend and Sentry. Each one is optional and off by default. The app's data stays in local SQLite; nothing here moves your database.

> Never paste keys in chat, in a file in this folder, or in GitHub. Type them only into the CareerOS Cloud page. Dashboard layouts change over time. If a button has moved, look for the same name nearby.

## 0. Before you start (once)

1. Start CareerOS: double-click `START-CAREEROS.bat` (or run `.\.venv\Scripts\python.exe -m careeros serve`). **Restart it after any code update**, otherwise old code stays loaded.
2. Open `http://127.0.0.1:8765` in your browser and sign in as **admin**.
3. Click **Cloud** in the left sidebar. You will see one card each for Supabase Storage, Cloudflare R2, Resend, Sentry and Supabase, plus a "Global cloud kill switch" card. A health dot per provider shows its last **Check health** result: not configured, unchecked, healthy, healthy (stale, older than 5 minutes), broken, or paused (hover for the reason).

How every card works:
- Fill the fields, then click **Save configuration**.
- Click **Check health**. A green result means a real request to the provider succeeded. A failure shows the reason, for example "HTTP 401" means the key or URL is wrong.
- Click **Enable** and confirm. A provider only does anything while it is enabled.
- Password-type fields are write-only: after saving, they show empty. That is normal. Re-enter a value only to replace it.
- "Disable all cloud" turns every provider off at once.

---

## 1. Supabase (connection check and optional sign-in)

What it does here: checks that your Supabase project is reachable with your public key and, once enabled, lets people sign in to CareerOS with a Supabase email/password (section 1e). CareerOS does not store app data in Supabase. The Postgres migration is not built and is not planned (see [DECISIONS.md](DECISIONS.md)).

### 1a. Create the account and project
1. Go to https://supabase.com and click **Start your project** / **Sign in**.
2. Sign in with GitHub (easiest) or email. Confirm your email if asked.
3. Click **New project**. If asked, create an organization first: name it anything, choose type **Personal**, plan **Free**.
4. Fill in:
   - **Name:** `careeros`
   - **Database password:** click **Generate a password**, then save it in a password manager. You will not need it for CareerOS today, but it cannot be viewed again.
   - **Region:** the one closest to you.
   - **Plan:** make sure it says **Free**. If it asks for a card or shows a paid price, stop and check.
5. Click **Create new project** and wait 1-2 minutes until it says the project is ready.

### 1b. Copy the URL and the public key
1. In the project, click the **gear icon "Project Settings"** at the bottom of the left menu.
2. Click **API** (or **API Keys**; newer dashboards split it into "API Keys" and "Data API").
3. **Project URL:** copy the value that looks like `https://abcdxyz.supabase.co`. If you only see a "Project ID", the URL is `https://<project-id>.supabase.co`. It must have no `/` path and no spaces.
4. **Public key:** copy ONE of these:
   - the **`anon` `public`** key (a very long string starting `eyJ`), or
   - the **Publishable key** (starts `sb_publishable_`).
5. Do NOT copy `service_role` or the **Secret key**. Those are powerful admin keys and CareerOS does not need them.

### 1c. Enter them in CareerOS
1. CareerOS, **Cloud**, **Supabase** card.
2. **Project URL:** paste the URL.
3. **Anon/public key (secret, write-only):** paste the public key.
4. Click **Save configuration**, then **Check health**. It should succeed. If it shows HTTP 401, the key does not belong to that project, or has extra spaces or quotes. Copy both again from the same project's page.
5. Click **Enable** and confirm.

### 1d. What else in Supabase?
Nothing is required for CareerOS today. Optional safety settings in the dashboard:
- **Project Settings, Billing:** confirm the plan says Free. Do not add a payment method.
- Free projects pause after about a week of no activity. Resume them from the dashboard if the health check fails with "paused" or a connection error. (Verify the current rule on Supabase's pricing page.)

### 1e. Supabase sign-in (optional)

What it does: when the Supabase card is **Enabled**, the CareerOS login page becomes a Supabase email + password form (**Welcome back → Sign in**), checked by Supabase Auth. The local username/password login stays available through **Use a local account instead**, so you can always get in if Supabase is down or paused.

Rules CareerOS applies:
- Supabase must report the email as **confirmed**; unconfirmed users are refused.
- On first sign-in a matching local account is created. Emails in the **admin emails** list become **admin** (an existing account with that email is promoted). Anyone else gets **Viewer** (read-only) only if **Allow self sign-up** is on; otherwise they are refused.
- **Allow self sign-up is ON by default** once Supabase is enabled. Anyone who can create a user in your Supabase project can then read your CareerOS data as a Viewer. Turn it off unless you want that.
- The Supabase password is sent to Supabase and is not stored by CareerOS.

Steps:
1. Complete 1a–1c and click **Enable** on the Supabase card.
2. On the same card open **Supabase sign-in (Auth)**.
3. Set **Allow self sign-up** on or off, enter admin emails (one per line or comma-separated), and click **Save access rules**.
4. Optional: enter a Supabase user's email and password and click **Test Supabase sign-in**. It reports whether Supabase accepted the login and which local role would apply; it does not sign you in.
5. Sign out; the login page now shows the Supabase email/password form. With self sign-up on, **Create an account → Create account** asks Supabase to create the user; Supabase sends its own confirmation email (check spam). Sign in after clicking the link.

In the Supabase dashboard: **Authentication → Providers → Email** must be enabled (it is by default on new projects; verify). Email-confirmation and rate-limit settings are under **Authentication**; Supabase's built-in email sender has a low hourly limit on the free plan — check provider pricing page; may be out of date.

Not verified: no live Supabase project has been used with this feature. It is covered only by automated tests with mocked HTTP responses.

### 1f. Supabase Storage (offsite backups, no card)

What it does: uploads your local database backup files to a **private** Supabase Storage bucket through Supabase's S3-compatible API. Local backups in `data\backups` remain the primary copy. The backup file is **not encrypted as a whole**, so keep the bucket private. If Cloudflare R2 is also enabled, R2 is used instead.

1. In the Supabase dashboard open **Storage → New bucket**. Name it e.g. `careeros-backups` (lowercase letters, numbers, dashes) and leave **Public bucket** off.
2. Open the Storage S3 settings (labelled **S3 Connection** / **S3 Access Keys** under Storage settings; labels may differ). Copy the **Endpoint** (looks like `https://<project-ref>.storage.supabase.co/storage/v1/s3`) and the **Region** (e.g. `us-east-1`).
3. Click **New access key**, name it `careeros`, and copy the **Access key ID** and **Secret access key**. The secret is shown once.
4. In CareerOS, **Cloud → Supabase Storage** card: fill **S3 endpoint**, **Region**, **Bucket**, **S3 access key ID**, **S3 secret access key**. Type the keys only here — never in chat, a file, or GitHub.
5. **Save configuration**, **Check health** (lists at most one object), then **Enable**.
6. Click **Upload latest backup to offsite storage** at the bottom of the page and confirm. Objects are stored as `backups/<filename>`. Check the bucket in the dashboard.

Free plan (check provider pricing page; may be out of date): about 1 GB file storage, 5 GB egress, a per-file upload limit of roughly 50 MB, and projects pause after a week of inactivity (uploads fail while paused). Large databases may exceed the per-file limit.

Not verified: no live upload to Supabase Storage has been performed; tests use mocked HTTP responses and a published SigV4 test vector.

---

## 2. Cloudflare R2 (offsite backups)

What it does: lets you upload your latest local backup to a Cloudflare bucket. Note that the backup file is **not encrypted as a whole**, so keep the bucket private (the default).

R2 has a free allowance, but Cloudflare may ask for a payment method to activate R2. If a card is required and you do not want one, skip R2 and use Supabase Storage (section 1f) or the local backups in `data\backups`. This project's own setup skipped R2 for that reason (see [DECISIONS.md](DECISIONS.md)).

### 2a. Create the account and bucket
1. Go to https://dash.cloudflare.com/sign-up and create an account. Verify your email.
2. In the left menu click **Storage & databases**, then **R2 object storage** (or **R2**).
3. If asked to activate R2, read the pricing text and the payment-method requirement, then continue only if you accept it. Stay on the free allowance and do not enable paid options.
4. Click **Create bucket**. **Bucket name:** `careeros-backups` (lowercase letters, numbers and dashes, 3-63 characters). Leave location on Automatic and storage class on Standard. Click **Create bucket**. Leave "Public access" off.

### 2b. Find your Account ID
1. On the R2 overview page, look on the right for **Account ID** (32 letters/numbers), and copy it. (It is also in the dashboard URL after `dash.cloudflare.com/`.)

### 2c. Create an access key (S3 token)
1. On the R2 overview page click **Manage API tokens** (right side), or **R2 API Tokens**.
2. Click **Create API token**.
3. **Token name:** `careeros`. **Permissions:** **Object Read & Write**. **Specify bucket(s):** choose **Apply to specific buckets only**, then pick `careeros-backups`. TTL: leave as default or set a long expiry.
4. Click **Create API Token**.
5. The next page shows **Access Key ID** and **Secret Access Key** once. Copy both now. The Secret Access Key cannot be shown again. (Ignore the "Token value" and the endpoint URL.)

### 2d. Enter them in CareerOS
1. **Cloud**, **Cloudflare R2** card.
2. Fill **Cloudflare account ID**, **Bucket**, **R2 access key ID**, **R2 secret access key**.
3. **Save configuration**, **Check health**, then **Enable**.
4. At the bottom of the Cloud page click **Upload latest backup to offsite storage** and confirm. If there is no backup yet, first create one: run `BACKUP-CAREEROS.bat` (or the backup action in the admin area), then upload.
5. Verify in the Cloudflare dashboard: R2, `careeros-backups`, Objects. The file should be listed.

### 2e. Other settings
- If the Cloudflare dashboard offers a **billing notification / budget alert**, turn it on.
- Check the current free allowance at https://developers.cloudflare.com/r2/pricing/ and keep usage far below it.

---

## 3. Resend (email sending)

What it does here: sends a test email, and system email from CareerOS when it needs to. Your Gmail/Outlook mailbox connections are separate and unaffected.

### 3a. Create the account
1. Go to https://resend.com and click **Sign up**. Use email or GitHub. Verify your email.
2. Check the plan is **Free** (https://resend.com/pricing). No card should be needed for Free.

### 3b. Pick a sender address (important)
Resend only sends from an address on a domain you have **verified**.
- **Without a domain (testing):** use the sender `onboarding@resend.dev`. Resend only delivers these to the email address of your own Resend account, which is enough to test.
- **With your own domain (real use):**
  1. In Resend click **Domains**, then **Add Domain**, and enter your domain, for example `example.com`.
  2. Resend shows DNS records (SPF, DKIM, and so on). Add each one at your domain registrar's DNS page exactly as shown.
  3. Click **Verify** and wait until the status is **Verified** (can take minutes to hours).
  4. Use an address such as `careeros@example.com` as the sender.

### 3c. Create the API key
1. Click **API Keys**, then **Create API Key**.
2. **Name:** `careeros`. **Permission:** **Sending access** (or Full access if Sending is not offered). **Domain:** choose your domain, or All.
3. Click **Add**, then copy the key (starts `re_`). It is shown only once.

### 3d. Enter in CareerOS
1. **Cloud**, **Resend** card.
2. **Resend API key:** paste the key. **Verified from address:** `onboarding@resend.dev` or your verified address.
3. **Save configuration**, **Check health**, **Enable**.
4. At the bottom, **Send test email to**: enter your own email address and click **Send test email**, confirm, then check your inbox and spam folder.
Note: "Check health" with a Sending-only key may report an error because the check reads domains. If health fails with HTTP 401/403 but the test email works, create a Full access key instead.

---

## 4. Sentry (error monitoring)

What it does: when enabled, unhandled server errors are reported to Sentry, with secrets removed first.

### 4a. Create the account and project
1. Go to https://sentry.io/signup/ and create an account. Pick the **Developer (free)** plan. Do not start a paid trial.
2. Create an organization if asked.
3. Click **Projects**, then **Create Project**.
4. **Platform:** choose **Python** (or FastAPI if listed). **Project name:** `careeros`. Click **Create Project**. Skip the SDK install steps; CareerOS does not use the Sentry package.

### 4b. Copy the DSN
1. Go to **Settings**, **Projects**, `careeros`, **Client Keys (DSN)**.
2. Copy the **DSN**. It looks like `https://<key>@o123456.ingest.sentry.io/1234567`.

### 4c. Enter in CareerOS
1. **Cloud**, **Sentry** card, paste into **Sentry DSN**.
2. **Save configuration**, **Check health** (this only checks the DSN looks valid; it sends nothing).
3. **Enable**, then click **Send test event** and confirm.
4. In Sentry open **Issues**. A "CloudTestEvent" should appear within a minute.

---

## 5. OAuth sign-in (Gmail, Outlook, GitHub, LinkedIn)

These are separate from the Cloud page. Their steps are in `docs/MAIL_SETUP.md` and `docs/CONNECTORS_SETUP.md`. Quick path from the CareerOS UI:
- **Email page:** easiest is an **app password** (IMAP). For OAuth use the setup card.
- **GitHub page:** paste a personal access token into the token form.
- **LinkedIn page:** follow the setup card (needs a LinkedIn developer app).
- While on `127.0.0.1:8765`, redirect URLs are `http://127.0.0.1:8765/...`. Always open the app at `127.0.0.1`, not `localhost`.
- After the Oracle deployment, change every redirect URL in Google, Microsoft and LinkedIn to your `https://your-domain` address and set `CAREEROS_MAIL_REDIRECT_BASE` in `deploy/.env`.

---

## 6. Final checklist

Tick each after seeing it work:
- [ ] Supabase: Check health is green, Enabled.
- [ ] Supabase sign-in (if used): self sign-up set as intended, admin emails saved, a test sign-in works, local login still works.
- [ ] Supabase Storage (if used): health green, uploaded backup visible in the private bucket.
- [ ] R2: health green, uploaded backup visible in the bucket.
- [ ] Resend: test email arrived.
- [ ] Sentry: test event visible in Issues.
- [ ] Billing pages of each provider say Free; no card added except where a provider required it and you agreed.
- [ ] You know where "Disable all cloud" is.

## 7. If something fails
- **HTTP 401 / 403:** wrong or mistyped key, or key from a different project.
- **"request failed":** no internet, wrong URL, or service paused.
- **Page looks old / Cloud missing:** restart CareerOS.
- Use "Disable all cloud" first if you are unsure; local features keep working.

## 8. Still not built
Supabase as the main database (not planned; SQLite stays), R2 or Supabase Storage as the main file store, TOTP two-factor sign-in (planned), and the Oracle VM deployment (see [DEPLOY_FREE.md](DEPLOY_FREE.md); untested). Dashboard steps above are written from general knowledge and were not re-checked against the live dashboards; free-plan limits must be confirmed on each pricing page (check provider pricing page; may be out of date).
