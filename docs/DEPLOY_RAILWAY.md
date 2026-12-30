# Deploy CareerOS on Railway

CareerOS is a single Python/FastAPI service. The repository root contains a Dockerfile; Railway should deploy that container, not try to infer a framework from the README.

## 1. Connect the correct source

Connect `AnilGupta108/careeros` on the `careeros` branch after that branch has been pushed. The repository root must include `Dockerfile`, `pyproject.toml`, and `src/careeros/`. Set Railway's root directory to `/`. In the service's build settings, select the Dockerfile builder if it is not selected automatically. The `railway.json` file configures deployment health/restart behavior; Railway's source branch is selected in service settings, not in that file.

The currently connected `AnilGupta108/careeros` repository was reported by Railway as containing only a Playwright README. This local workspace contains the CareerOS source, but it has no configured Git remote and its project files are uncommitted. It must be safely published to the intended GitHub repository before Railway can build it.

## 2. Configure the service

- **Builder:** Dockerfile (`/Dockerfile`).
- **Start command:** leave empty to use the Dockerfile command `python -m careeros serve`.
- **Health check path:** `/api/health`.
- **Public domain:** generate a Railway domain or connect a domain you control.
- **Persistent volume:** mount at `/data`. This path stores the SQLite database, encryption key, backups, and logs. The container entrypoint makes the mounted path writable and then drops privileges to the non-root `app` user. A deployment without a persistent volume can lose application data and make encrypted credentials unreadable.

Set these non-secret service variables:

| Variable | Value |
|---|---|
| `CAREEROS_HOME` | `/data` |
| `CAREEROS_HOST` | `0.0.0.0` |
| `CAREEROS_SECURE_COOKIES` | `1` |
| `CAREEROS_MAIL_REDIRECT_BASE` | `https://<your-public-domain>` |

Railway injects `PORT`. CareerOS uses `PORT` if `CAREEROS_PORT` is not set; do not set a fixed `CAREEROS_PORT` on Railway.

Railway service variables are kept separately from the deployed image and normally remain set across code redeploys. The `/data` volume persists across normal deploys of the same Railway service/environment. Do not remove the service volume, recreate the environment, or replace `secret.key`. Keep a secure backup of both the database and `secret.key`; they must be restored together. Provider keys saved in CareerOS are encrypted using that key.

## 3. First sign-in and integrations

After deployment is healthy, open the HTTPS domain and create the initial administrator account. Add provider credentials only in the relevant CareerOS UI cards; do not put them in Git, this document, or chat. Configure each OAuth provider with the exact HTTPS callback URL displayed by CareerOS.

Keep the volume and `secret.key` backed up together with the database. Restoring a database without its matching encryption key prevents access to stored secrets and may require resetting two-step verification.

## Cost and production caveats

Railway may require paid usage after its trial or credits expire. The Railway dashboard showed a remaining trial/credit balance when this deployment was inspected; this is not evidence of permanent free hosting. Check Railway's current pricing and limits before deploying.

This deployment configuration does not turn CareerOS into a multi-tenant SaaS. Its SQLite database and user roles are not per-customer isolated. Do not expose one shared instance to unrelated customers. Domain ownership, provider account costs, backups, OAuth production configuration, legal obligations, and live integration checks remain the operator's responsibility.
