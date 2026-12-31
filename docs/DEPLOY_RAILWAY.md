# Deploy CareerOS on Railway

CareerOS is a single Python/FastAPI service. The repository root contains a Dockerfile; Railway should deploy that container, not try to infer a framework from the README.

## 1. Connect the correct source

Connect `AnilGupta108/careeros` on the `careeros` branch after that branch has been pushed. The repository root must include `Dockerfile`, `pyproject.toml`, and `src/careeros/`. Set Railway's root directory to `/`. In the service's build settings, select the Dockerfile builder if it is not selected automatically. The root `railway.toml` file configures the builder, start command, health check, restart policy and a single replica; Railway's source branch is selected in service settings, not in that file.

The `careeros` branch contains the CareerOS source and must be selected as the Railway service branch. Do not declare `VOLUME /data` in the Dockerfile; Railway volumes are attached in the service settings.

## 2. Configure the service

- **Builder:** Dockerfile (`/Dockerfile`).
- **Start command:** set by `railway.toml`: `/usr/local/bin/careeros-entrypoint python -m careeros serve` (identical to the Dockerfile ENTRYPOINT + CMD; the entrypoint fixes `/data` ownership and drops root).
- **Health check path:** `/health` (unauthenticated alias of `/api/health`; it also reports the detected deployment mode).
- **Replicas:** exactly 1. State is SQLite on the volume; a second replica would run a second scheduler and corrupt nothing but waste credit and duplicate fetches.
- **Public domain:** generate a Railway domain or connect a domain you control.
- **Persistent volume:** mount at `/data`. This path stores the SQLite database, encryption key, backups, and logs. The container entrypoint makes the mounted path writable and then drops privileges to the non-root `app` user. A deployment without a persistent volume can lose application data and make encrypted credentials unreadable.

Set these non-secret service variables:

| Variable | Value |
|---|---|
| `CAREEROS_HOME` | `/data` |
| `CAREEROS_HOST` | `0.0.0.0` |
| `CAREEROS_ENV` | `production` (optional on Railway — `RAILWAY_*` variables are detected automatically) |
| `CAREEROS_SECURE_COOKIES` | `1` |
| `CAREEROS_PUBLIC_URL` | `https://<your-public-domain>` (optional; defaults to `https://$RAILWAY_PUBLIC_DOMAIN`) |
| `CAREEROS_MAIL_REDIRECT_BASE` | `https://<your-public-domain>` (OAuth callbacks; falls back to the public URL) |

Optional cost guardrails (defaults shown are what Railway gets automatically because low-resource mode turns on when `RAILWAY_*` variables are present):

| Variable | Railway default | Meaning |
|---|---|---|
| `CAREEROS_LOW_RESOURCE_MODE` | `1` (auto) | `0` disables the low-resource profile below |
| `CAREEROS_WORKERS` | `1` | General background workers (plus one sync/scheduler thread). Local default is 3 |
| `CAREEROS_SYNC_INTERVAL_SECONDS` | `21600` (6 h) | Per-source refresh interval; minimum 900 in low-resource mode |
| `CAREEROS_SYNC_SWEEP_SECONDS` | `300` | How often the scheduler looks for due sources |
| `CAREEROS_SYNC_PARALLEL` | `1` | Sources fetched concurrently |
| `CAREEROS_AUTO_SEED` / `CAREEROS_AUTO_SEED_COUNT` | `1` / `60` | Seed a starter set of public ATS boards on first run (`CAREEROS_AUTO_SEED=0` disables) |
| `CAREEROS_MAX_NEW_JOBS_PER_SOURCE` | `300` | New postings accepted per source per sweep |
| `CAREEROS_MAX_OPEN_JOBS` | `15000` | Open-job ceiling; ingestion of new jobs pauses above it |
| `CAREEROS_JOB_RETENTION_DAYS` | `30` | Jobs not seen in a scan for this long are archived as closed (never deleted) |
| `CAREEROS_MAX_DB_MB` | catalogue default | Storage cap; syncing pauses when full |
| `CAREEROS_FORWARDED_ALLOW_IPS` | `*` in cloud | Proxies trusted for `X-Forwarded-Proto/Host` (needed for secure cookies behind Railway's proxy) |

Failing sources back off exponentially (fail count drives `next_run_at`) and after 5 consecutive failures the circuit opens for 24 h (or until you press Retry in **Live status → Source health**). Discovery uses public JSON APIs (Greenhouse, Lever, Ashby, Workable, SmartRecruiters, Recruitee, Remotive, RemoteOK, Himalayas, Jobicy, Arbeitnow, plus keyed Adzuna/Startup Jobs); no headless browser runs on the server.

Railway injects `PORT`. CareerOS uses `PORT` if `CAREEROS_PORT` is not set; do not set a fixed `CAREEROS_PORT` on Railway.

Railway service variables are kept separately from the deployed image and normally remain set across code redeploys. The `/data` volume persists across normal deploys of the same Railway service/environment. Do not remove the service volume, recreate the environment, or replace `secret.key`. Keep a secure backup of both the database and `secret.key`; they must be restored together. Provider keys saved in CareerOS are encrypted using that key.

## 3. First sign-in and integrations

After deployment is healthy, open the HTTPS domain and create the initial administrator account. Add provider credentials only in the relevant CareerOS UI cards; do not put them in Git, this document, or chat. Configure each OAuth provider with the exact HTTPS callback URL displayed by CareerOS. If the Email or LinkedIn page shows "OAuth redirect needs attention", it names the variable to set (normally `CAREEROS_MAIL_REDIRECT_BASE=https://<your-public-domain>`). The sidebar shows `Cloud · Production` when the deployment is detected correctly.

Keep the volume and `secret.key` backed up together with the database. Restoring a database without its matching encryption key prevents access to stored secrets and may require resetting two-step verification.

## Cost and production caveats

Railway may require paid usage after its trial or credits expire. The Railway dashboard showed a remaining trial/credit balance when this deployment was inspected; this is not evidence of permanent free hosting. Check Railway's current pricing and limits before deploying.

This deployment configuration does not turn CareerOS into a multi-tenant SaaS. Its SQLite database and user roles are not per-customer isolated. Do not expose one shared instance to unrelated customers. Domain ownership, provider account costs, backups, OAuth production configuration, legal obligations, and live integration checks remain the operator's responsibility.
