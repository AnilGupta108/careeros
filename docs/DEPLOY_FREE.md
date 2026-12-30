# Free cloud deployment (Oracle Always Free + Docker + Caddy)

Status: configuration written and unverified. Nothing is deployed yet, and I could not build the Docker image here, because Docker is not tested on this machine. Every limit below comes from my recollection, not from a live check. Confirm each at the official pages before relying on it.

## Architecture (one free VM)
Caddy (automatic HTTPS) -> CareerOS container (FastAPI + SQLite + in-process worker pool) -> Docker volume `careeros-data`.
This keeps SQLite, so nothing is rewritten and your data and features stay as they are. The frontend is served by the same app, so there is no separate frontend host.

## Why Oracle Always Free
It is the only option I know of that offers an always-on VM with persistent disk at $0. Render's free tier sleeps and has no persistent disk. Hugging Face Spaces free storage is ephemeral. Cloudflare Pages and Workers can't run this Python app, its workers or Playwright.
Caveats (verify at https://www.oracle.com/cloud/free/):
- Signup needs a card for an identity check. Stay on "Always Free" shapes only, which are the Ampere A1 or AMD micro VMs. Do not upgrade the account to Pay As You Go.
- Capacity in some regions is often unavailable; retry later or try another availability domain.
- Idle Always Free instances may be reclaimed. Keep the app lightly used.
- A1 gives far more RAM than the micro shape, so pick A1 (e.g. 1 OCPU / 6 GB) if available.

## Manual steps (these need you)
1. Create an Oracle Cloud account (Always Free). Create an Ubuntu 22.04/24.04 instance (Ampere A1 if available). Add your SSH public key.
2. In the VCN security list, add ingress rules for TCP 80 and 443 from 0.0.0.0/0.
3. Get a free hostname, e.g. DuckDNS, and point it at the VM public IP.
4. SSH in, then run:
   ```
   git clone <your repo> ~/careeros && cd ~/careeros
   bash deploy/setup-vm.sh      # Docker, firewall, nightly backup cron
   nano deploy/.env             # set DOMAIN etc. (no secrets needed here)
   bash deploy/deploy.sh        # build, start, health check
   ```
5. Open https://YOUR_DOMAIN, create the admin account, and enter API keys and OAuth secrets in the app UI.
6. For the GitHub/Google/Microsoft/LinkedIn sign-ins, set each redirect URL to your https domain (`CAREEROS_MAIL_REDIRECT_BASE`).

## CI/CD
`.github/workflows/ci.yml` runs tests, `pip-audit` (advisory) and a Docker build on every push. Auto-deploy runs only if you set the repo variable `DEPLOY_ENABLED=true` and the secrets `VM_SSH_KEY` and `VM_HOST`. It needs the repo cloned at `~/careeros` on the VM and an `ubuntu` user. The repo must be pushed to GitHub first; this folder is not a git repo yet.

## Backups and restore
- `deploy/backup.sh` runs nightly (03:15 cron). It makes consistent SQLite snapshots, runs an integrity check, and keeps 14 local archives. It uploads to Cloudflare R2 if `R2_BUCKET`, `R2_ENDPOINT` and AWS-style keys are set (R2 free allowance is about 10 GB; verify).
- Restore: `docker compose stop app`, copy the `.db` files from an archive back into the `careeros-data` volume, `docker compose start app`.
- Local backups on the same VM are not disaster protection. Use R2 or download copies.

## Security
Caddy provides TLS and HSTS. `CAREEROS_SECURE_COOKIES=1` is set by compose so session cookies carry the Secure flag. The container runs as a non-root user. The app already has CSRF tokens, login lockout, roles and an audit log. Secrets live in the app's encrypted vault, not in the repo.

## What is not done or not free
- No Supabase, R2-as-primary storage, Resend or Sentry integration. These would need new provider code; ask if you want them added one at a time.
- No admin "Cloud infrastructure" dashboard yet. A real one needs health checks against a live deployment.
- Playwright browser automation is not installed in the image, because the app does not use it.
- AI API inference is not free forever. Use free-tier keys such as Gemini and watch quota.
- Single VM means a single point of failure.

## Migrating existing local data
Stop the local server, then copy `data\` into the volume, e.g.
`docker cp data/. $(docker compose ps -q app):/data/` and restart the app. Verify by logging in and checking record counts.
