# CareerOS Instructions

Everything you need to do yourself, in order. Detailed provider steps are in [CLOUDGUIDE.md](./CLOUDGUIDE.md). Never type passwords, keys or tokens into chat or into files; enter them only in the CareerOS app.

## 1. Start or restart CareerOS
1. Close any running CareerOS window, or run `STOP-CAREEROS.bat`.
2. Double-click `START-CAREEROS.bat` (first time on a new PC: `INSTALL-CAREEROS.bat`).
3. Open `http://127.0.0.1:8765` (use `127.0.0.1`, not `localhost`) and sign in.
4. Press **Ctrl+F5** once so the browser loads the new design.
Restart after every code update, otherwise old code stays loaded.

## 2. Check the cloud services (Cloud page, admin only)
Open **Cloud** in the sidebar.

**Supabase** (already configured)
1. Click **Check health**. Expected: success.
2. It is a connection check only; your data stays in local SQLite.

**Sentry** (already configured)
1. Platform choice in Sentry: Python or FastAPI. Do not install the Sentry SDK or paste its sample code.
2. In CareerOS: **Check health** (checks the DSN format only), then **Enable**.
3. Click **Send test event** and confirm.
4. In Sentry, open **Issues**. A "CloudTestEvent" should appear within about a minute.

**Resend** (already configured)
1. Restart CareerOS first (the health check was fixed for Sending-only keys).
2. Click **Check health**. A message such as "key accepted (sending-only access)" is a success.
3. Click **Enable**.
4. Enter your own email in **Send test email to**, click **Send test email**, confirm.
5. Check inbox and spam. If the sender is `onboarding@resend.dev`, mail only reaches your own Resend account email. To send to others, verify a domain in Resend (Domains, Add Domain, add the DNS records, Verify) and use an address on it.
6. If Check health returns HTTP 401 with a real bad key, create a new key in Resend (API Keys, Create API Key) and paste it in again.

**Cloudflare R2** (optional, skip if you do not want a billing form)
- R2 only stores offsite copies of backups. The app works without it.
- Leave the R2 card empty and disabled.

## 3. Backups without Cloudflare
- Local backups: the **Backups** page, or `BACKUP-CAREEROS.bat`. Files are in `data\backups`.
- Offsite copy, no card needed: download a backup from the Backups page and put it in Google Drive or OneDrive. Do this regularly. Backup files are not encrypted as a whole, so keep them private.
- Optional later: ask for Supabase Storage as an automatic backup target (1 GB free, no card). It needs a bucket and a service key entered only in the app.

## 3a. Supabase Storage keys (automatic offsite backup — now built)

**Where to enter them:** CareerOS → **Cloud** page → **Supabase Storage** card. Fill: S3 endpoint (`https://<ref>.storage.supabase.co/storage/v1/s3`), Region (shown next to the endpoint in Supabase), Bucket, S3 access key ID, S3 secret access key → **Save** → **Check health** → **Enable** → **Upload latest backup to offsite storage**. Never paste the keys in chat. Not yet verified against a live project.

Not built yet. Do these steps now so the keys are ready; I add the feature when you ask. Dashboard names may differ slightly. Free plan: about 1 GB storage and a per-file size limit (about 50 MB; confirm at supabase.com/pricing). No card needed.

1. Sign in at https://supabase.com/dashboard and open your project.
2. Left menu, **Storage**. Click **New bucket**. Name it `careeros-backups`. Leave **Public bucket OFF** (private). Click **Create**.
3. Find your project reference: **Project Settings** (gear), **General**, copy **Reference ID** (about 20 letters).
4. Get the access key and secret, option A (preferred, S3-compatible):
   1. **Storage**, **Settings** (or **S3 Connection** at the top of the Storage page).
   2. Note the **Endpoint** (looks like `https://<ref>.storage.supabase.co/storage/v1/s3`) and the **Region**.
   3. Under **Access keys**, click **New access key**, give it a name, and create it.
   4. Copy the **Access key ID** and **Secret access key** immediately. The secret is shown once. Store them in a password manager.
5. Option B (if A is not shown): **Project Settings**, **API Keys**, copy the **service_role** (legacy) or **Secret key** (`sb_secret_...`). This key bypasses all security, so never put it in a file, chat or GitHub, and never use it in a browser.
6. Keep these four values ready: project reference, endpoint, region, access key ID plus secret.
7. Never post the secret in chat. When the feature exists, you will enter these values in **Cloud**, in the Supabase card.

## 3c. Supabase sign-in (optional, local login stays as fallback)

1. Supabase → **Authentication → Users → Add user**, enter your email and a password, and tick **Auto Confirm User**. Also turn off open sign-ups under **Authentication → Sign In / Providers → Allow new users to sign up**.
2. CareerOS → **Cloud → Supabase** card must be saved and **Enabled** (project URL plus the anon key).
3. In CareerOS, create a local account whose **username is exactly that email** (Users page, or the first-run setup). Roles are managed locally.
4. The login page now shows **Sign in with Supabase**. Enter the email and Supabase password.

Supabase only proves who you are. A Supabase user with no matching local account is refused. If Supabase is paused or offline, use the normal local login.

## 3d. Two-step verification (optional, free, offline)

1. Install an authenticator app on your phone (Google Authenticator, Microsoft Authenticator, Aegis, 2FAS or Bitwarden).
2. CareerOS → **Settings** (sidebar, Admin group) → **Two-step verification** → **Turn on**, and enter your current password. If you sign in with Supabase, enter your Supabase password.
3. In the app, add an account manually and type the key shown (spaces do not matter), or open the `otpauth://` link on the phone. There is no QR code.
4. Type the 6-digit code from the app and click **Confirm**.
5. Save the 10 recovery codes (**Copy** or **Download .txt**) in a password manager, tick **I saved these**, then **Done**. They are shown only once; each works once.
6. From now on, sign-in asks for the 6-digit code after your password. Lost phone: click **Use a recovery code**.
7. Locked out completely: an admin can use **Users → Reset 2FA**. If you are the only admin, run `.\.venv\Scripts\python.exe -m careeros reset-2fa <username>` from the CareerOS folder on the computer that runs it.

Five wrong codes or passwords lock sign-in for 15 minutes.

## 3b. Manual backup copy (works today, free, no card)
Why: the backup in `data\backups` sits on the same computer as the app. If the disk dies, is stolen, or Windows breaks, the backup is lost too. A second copy somewhere else protects you. Do this weekly, and after big changes.

Step 1, make a fresh backup
1. Double-click `BACKUP-CAREEROS.bat` in the CareerOS folder. A window prints the backup file name. Press any key to close it.
   Or in the app: **Backups** page, click the create/backup button.
2. Open File Explorer, go to `D:\anilgupta\wing\data\backups`. Sort by Date modified; the newest file is the one just made.

Step 2, copy it to Google Drive (15 GB free, no card)
1. Go to https://drive.google.com and sign in.
2. Click **New**, **New folder**, name it `CareerOS backups`, **Create**. Open it.
3. Drag the newest backup file from File Explorer into the browser window. Wait for "Upload complete".
4. Check the file shows in the folder with a size above zero.

Alternative: OneDrive (5 GB free). Open https://onedrive.live.com, create a folder, drag the file in. Or, with the OneDrive app installed, copy the file into your OneDrive folder in File Explorer.

Step 3, protect it
- Backup files are not encrypted. They contain your data, so keep the Drive folder private: never click **Share** on it. Turn on 2-step verification on the Google or Microsoft account.
- Optional: right-click the file, **Send to**, **Compressed (zipped) folder**, then upload the zip. This does not add a password, so privacy still depends on the account.

Step 4, test restoring once (important)
1. Close CareerOS (`STOP-CAREEROS.bat`).
2. Run `.\.venv\Scripts\python.exe -m careeros restore <path to backup file>` from the CareerOS folder (the `restore` option exists; use `-h` to see its arguments).
3. Start CareerOS and check that your data is there. Do this on a copy of the folder if unsure.

Step 5, tidy up
- Keep the latest 4 to 5 copies in Drive and delete older ones so you stay under the free space.

## 4. Sign in to Email, GitHub and LinkedIn

- **Email page:** easiest is an IMAP app password (Gmail needs 2-step verification first; Outlook may refuse app passwords). OAuth setup cards are also there.
- **GitHub page:** create a personal access token on GitHub and paste it into the token form.
- **LinkedIn page:** follow the setup card. LinkedIn only allows sign-in and posting.
- See [MAIL_SETUP.md](./MAIL_SETUP.md) and [CONNECTORS_SETUP.md](./CONNECTORS_SETUP.md).

## 5. AI providers
Open **AI & APIs** and add free-tier keys (for example Gemini). Free quotas run out; if a provider reports rate limit or a rejected key, check the key and quota in that provider's dashboard.

## 6. Oracle Always Free deployment (later)
Full steps in [DEPLOY_FREE.md](./DEPLOY_FREE.md):
1. Create an Oracle Cloud Always Free account and an Ubuntu VM; open ports 80 and 443 in its security list.
2. Get a free hostname (for example DuckDNS) pointing at the VM IP.
3. Push this folder to GitHub (it is not a git repo yet).
4. On the VM: `git clone`, `bash deploy/setup-vm.sh`, edit `deploy/.env` (set `DOMAIN`), `bash deploy/deploy.sh`.
5. Enter secrets in the app UI. Change OAuth redirect URLs to your https domain.
6. Optional CI auto-deploy: set repo variable `DEPLOY_ENABLED=true` and secrets `VM_SSH_KEY`, `VM_HOST`.

## 7. Safety checks
- Every provider is off until you enable it. **Disable all cloud** on the Cloud page turns them all off.
- Check each provider's billing page and confirm it says Free; add no card unless you accept it.
- Free-tier limits change. Confirm them on each provider's pricing page.

## 8. If something fails
- HTTP 401/403: wrong or mistyped key, or key from another project.
- "request failed": no internet, wrong URL, or paused service (Supabase pauses free projects after about a week of inactivity).
- New page or feature missing: restart CareerOS, then Ctrl+F5.
- Port 8765 busy: another CareerOS is running; run `STOP-CAREEROS.bat`.

## 9. Not built yet
Postgres/Supabase as the main database, Supabase login, Supabase Storage backups, R2 as primary storage, and the live Oracle deployment.
