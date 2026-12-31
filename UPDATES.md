# How to update CareerOS after a code change

Railway builds from the `careeros` branch of `AnilGupta108/careeros`. Pushing to that branch redeploys the live app automatically.

Live app: https://careeros-production-5706f1d7.up.railway.app

## Every time you change code

Run these in `d:\anilgupta\wing2` (PowerShell).

0. To run the changed code on this PC, double-click `RunSetup.bat`, or `STOP-CAREEROS.bat` then `START-CAREEROS.bat`. Setup only reinstalls dependencies when `pyproject.toml` changed.

1. Check the JavaScript you edited:

   ```powershell
   node --check src\careeros\static\pages.js
   ```

2. Run the tests (all must pass):

   ```powershell
   .\.venv\Scripts\python.exe -m pytest -q
   ```

3. Check you are on the right branch and see what changed:

   ```powershell
   git branch --show-current
   git status --short
   ```

   The branch must be `careeros`, not `main`.

4. Commit only the files you changed. Never use `git add .`, and never add `.vscode/`, `data/`, `.env`, `secret.key` or any `*.db` file:

   ```powershell
   git add src tests docs UPDATES.md
   git commit -m "Describe the change"
   ```

5. Push:

   ```powershell
   git push origin careeros
   ```

   If Git says the remote has work you do not have, run `git pull --no-rebase origin careeros`, fix conflicts, run the tests again, then push.

6. Wait about 1-2 minutes, then check the live app:

   ```powershell
   curl.exe -s https://careeros-production-5706f1d7.up.railway.app/api/health
   ```

   You should see `"ok":true` and `"worker_alive":true`.

7. Hard-refresh the browser (Ctrl+F5), or open a private tab on your phone. Old scripts can be cached.

## What stays the same after a deploy

- Data and credentials live on the Railway volume at `/data` (database and `secret.key`). A redeploy does not erase them.
- Never delete or replace the volume or `secret.key`, or saved keys become unreadable.
- The Railway trial volume is only about 0.5 GB. The job catalogue is capped at 55% of the volume (or `CAREEROS_MAX_DB_MB`) and syncing pauses when free space runs low. If the volume ever fills, start-up compacts the database automatically, removing only old public catalogue jobs that no user record uses; user data is never removed. The Deploy Logs then show a `storage: ... compacted` line.
- Keys and secrets are entered only inside the app (Cloud and AI pages). They are never put in code, in Git or in chat.

## If a deploy fails

1. Open Railway, then the `careeros` service, then Deployments, and read the Build and Deploy logs.
2. Fix the code, then repeat steps 1-6.
3. To go back, revert the commit and push:

   ```powershell
   git revert HEAD
   git push origin careeros
   ```

## Environment variables (Railway, service Variables)

| Variable | Value |
| --- | --- |
| `CAREEROS_HOME` | `/data` |
| `CAREEROS_SECURE_COOKIES` | `1` |
| `CAREEROS_MAIL_REDIRECT_BASE` | the live URL above |

Changing a variable in Railway redeploys the service.

## Keep notes of each change

Add one line per change under this heading.

### Change log

- 2026-12-30: Admin/User sign-in tabs and mobile-friendly login.
- 2026-12-30: Appearance & device settings page (theme, mode, density, accessibility, presets).
- 2026-12-31: Resume Studio (Profile → Resume Studio): tailored resumes from verified facts, ATS score, one-click suggestions, 6 templates, PDF/Word/TXT, recruiter view, versions, plans. New dependency `reportlab`.
- 2026-12-31: Resume Studio "Fix everything → 90+": one-click apply of all suggestions plus attested confirmation of missing skills; reaches 90–100 only when your confirmed skills cover the posting.
- 2026-12-31: Per-user data isolation: each account sees only its own profile facts, resumes, Studio builds, applications, scores, contacts, outreach, chat and preferences. Admin "View as" (Users page) is read-only and audited. Jobs, sources, AI/cloud keys stay shared and admin-managed. Database migration 9 runs automatically on deploy.
- 2026-12-31: Fixed the crash after the isolation deploy: the volume was full, so migration 9 could not run. Added start-up compaction, a volume-aware catalogue cap, a WAL size limit, streamed (low-memory) rescoring, and per-user scores are rebuilt in the background after the upgrade.
- 2026-12-31: One-click local setup: `RunSetup.bat` installs Python if missing, (re)builds `.venv`, installs dependencies, picks a free port, starts CareerOS, opens the browser and adds a desktop shortcut.
