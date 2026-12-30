# Windows quick start

CareerOS is a local FastAPI application. Python 3.11 or newer is required. The browser UI is served by CareerOS; Node.js is not required to run it.

## Install

From the project directory, create a virtual environment only if `.venv` does not already exist:

```powershell
py -3 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -e ".[dev]"
```

## Start

Keep CareerOS bound to loopback for local use. Set `CAREEROS_HOME` to a user-owned data directory; if omitted, the application uses a `data` directory under the current working directory.

```powershell
$env:CAREEROS_HOME = Join-Path $env:LOCALAPPDATA "CareerOS"
$env:CAREEROS_HOST = "127.0.0.1"
$env:CAREEROS_PORT = "8765"
.\.venv\Scripts\python.exe -m careeros serve
```

Open `http://127.0.0.1:8765`. On first run, create the administrator account yourself; CareerOS has no default login. Check `http://127.0.0.1:8765/api/health` for service health. Press `Ctrl+C` in the server terminal to stop it.

These environment-variable assignments apply to the current PowerShell session. Use the same `CAREEROS_HOME` whenever you restart CareerOS to reopen the same local database. Mail provider setup is documented in [MAIL_SETUP.md](./MAIL_SETUP.md).

## Backup and restore

With the same virtual environment and data-home setting:

```powershell
.\.venv\Scripts\python.exe -m careeros backup
```

Stop CareerOS before restoring a database:

```powershell
.\.venv\Scripts\python.exe -m careeros restore "C:\path\to\careeros-backup.db"
```

## Reset two-step verification

If a user (including the only administrator) has lost both the authenticator app and the recovery codes, reset their two-step verification from the machine that holds the data, using the same `CAREEROS_HOME`:

```powershell
.\.venv\Scripts\python.exe -m careeros reset-2fa "username"
```

The user can then sign in with the password only and turn two-step verification on again in **Settings**. The reset is audited as `2fa.cli_reset`.

## Local data protection

The SQLite database contains candidate facts and evidence and is not encrypted by the application. Store it under a protected Windows user profile and protect the device with Windows account security and disk encryption. OAuth credentials use the local Vault, whose key protection is limited to filesystem permissions; this is not a hardened secrets boundary.
