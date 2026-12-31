# CareerOS

CareerOS is a local-first career operations platform. It discovers jobs from configured sources, scores matches, prepares evidence-backed application materials, and keeps external submissions behind a manual approval step.

## Run on Windows

**One click:** unzip the folder anywhere and double-click **`RunSetup.bat`**. It:

1. finds Python 3.12/3.13 (or 3.11+), or installs Python 3.12 for your user (winget, else python.org; no admin rights);
2. creates `.venv` (and rebuilds one copied from another PC);
3. installs CareerOS and its dependencies;
4. picks a free port if 8765 is busy (remembered in `data\port.txt`);
5. starts CareerOS, checks its health and opens `http://127.0.0.1:8765`;
6. adds a **CareerOS** desktop shortcut.

On first run, create the administrator account in the browser. Running `RunSetup.bat` again is safe: it only reinstalls when
`pyproject.toml` changed or the folder moved. The log is in `data\logs\setup.log`.

| File | Use |
|---|---|
| `RunSetup.bat` | Set up (first time, after updating the code, or to repair) and start |
| `START-CAREEROS.bat` / desktop shortcut | Start and open the browser |
| `STOP-CAREEROS.bat` | Stop the background server |
| `HEALTH-CHECK.bat` | Show environment and server status |
| `BACKUP-CAREEROS.bat` | Back up the database |

When sharing the folder as a zip, leave out `data\` (your database and `secret.key`) and `.venv\`; setup recreates both.

Manual alternative:

```powershell
cd D:\path\to\careeros
.\.venv\Scripts\python.exe -m careeros serve
```

## Deploy on Railway

Railway builds the root `Dockerfile`. Configure the service as follows:

1. Connect the GitHub repository containing this project on the `careeros` branch (the repository root must include `Dockerfile`, `pyproject.toml`, and `src\careeros`). Keep the Railway root directory as `/`.
2. Add a Railway Volume mounted at `/data`. The SQLite database, encryption key, backups, and logs are stored there; without this volume, they will not survive a redeploy. The container entrypoint fixes volume ownership and then runs CareerOS as a non-root user.
3. Set `CAREEROS_SECURE_COOKIES=1` in the Railway service variables.
4. Deploy and wait for the `/api/health` health check. Visit the generated HTTPS domain and create the administrator account.
5. Add external provider credentials inside the CareerOS UI, not to Git. For OAuth providers, set their HTTPS callback URLs to the deployed domain and configure `CAREEROS_MAIL_REDIRECT_BASE` to that same base URL.

Railway supplies `PORT`; CareerOS uses it automatically when `CAREEROS_PORT` is not set. `CAREEROS_HOST` is set to `0.0.0.0` in the container. The Docker health check uses the same port.

Railway usage, persistent storage, and outbound email/API providers may have charges or plan limits. Check current provider pricing before enabling them. Do not treat a free trial or credit as a permanent free production plan.

## Data and security

- CareerOS uses SQLite and does not require Postgres.
- Persist `/data` and keep access to it restricted. It contains personal career information and the key used to encrypt stored credentials.
- Keep backups, protect the administrator password, enable secure cookies on public HTTPS deployments, and do not commit `.env`, `data`, credentials, or key files.
- AI providers may incur charges or impose quotas. Review their terms and pricing before configuring them.

See [`docs/INSTALLATION.md`](docs/INSTALLATION.md), [`docs/DEPLOY_RAILWAY.md`](docs/DEPLOY_RAILWAY.md), [`docs/DEPLOY_FREE.md`](docs/DEPLOY_FREE.md), and [`docs/SECURITY_MODEL.md`](docs/SECURITY_MODEL.md) for additional setup and operational details.
