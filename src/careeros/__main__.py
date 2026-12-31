from __future__ import annotations

import argparse
import copy
import logging
import os
import shutil
import socket
import sqlite3
import sys
import urllib.request

from .config import load_config
from .runtime import detect


class OAuthAccessLogFilter(logging.Filter):
    def filter(self, record: logging.LogRecord) -> bool:
        args = record.args
        if isinstance(args, tuple) and len(args) == 5:
            client, method, target, version, status = args
            if method == "GET" and isinstance(target, str) and target.startswith("/api/mail/oauth/"):
                record.args = (client, method, target.split("?", 1)[0], version, status)
        return True


def port_free(host: str, port: int) -> bool:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        try:
            s.bind((host, port))
        except OSError:
            return False
    return True


def port_busy_message(host: str, port: int) -> str:
    url = f"http://{host}:{port}"
    try:
        with urllib.request.urlopen(f"{url}/api/health", timeout=2) as r:
            running = r.status == 200 and b'"ok"' in r.read(500)
    except Exception:
        running = False
    if running:
        return (f"CareerOS is already running at {url} - open it in your browser, "
                "or stop the other server first (Ctrl+C in its terminal).")
    return (f"Port {port} on {host} is in use by another program. Stop it, or set "
            "CAREEROS_PORT to a different port.")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="careeros")
    sub = parser.add_subparsers(dest="cmd")
    sub.add_parser("serve")
    sub.add_parser("backup")
    restore = sub.add_parser("restore", help="offline restore; stop the server first")
    restore.add_argument("file")
    reset = sub.add_parser("reset-2fa", help="turn off two-step verification for a user (local machine access required)")
    reset.add_argument("username")
    args = parser.parse_args(argv)
    config = load_config()
    config.ensure_dirs()

    if args.cmd == "reset-2fa":
        from .db import Database
        from .mfa import TwoFactor
        from .security import Auth, Vault
        db = Database(config.db_path)
        user = db.one("SELECT id, username FROM users WHERE lower(username)=?", (args.username.strip().lower(),))
        if not user:
            print(f"no user named {args.username!r} in {config.db_path}", file=sys.stderr)
            return 1
        TwoFactor(db, Vault(db, config.key_path), Auth(db)).reset(user["id"], "cli", "2fa.cli_reset")
        print(f"two-step verification turned off for {user['username']}; they can sign in with their password and enrol again")
        return 0

    if args.cmd == "backup":
        from datetime import datetime, timezone
        target = config.backup_dir / f"careeros-{datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%SZ')}.db"
        src, dst = sqlite3.connect(config.db_path), sqlite3.connect(target)
        src.backup(dst)
        src.close()
        dst.close()
        from .cloud import backup_created
        from .db import Database
        from .security import Vault
        db = Database(config.db_path)
        outcome = backup_created(db, Vault(db, config.key_path), target, "cli")
        print(target)
        if outcome.get("r2") != "skipped":
            print(f"R2 backup upload: {outcome['r2']}")
        return 0
    if args.cmd == "restore":
        if config.db_path.exists():
            shutil.copy2(config.db_path, config.db_path.with_suffix(".pre-restore"))
        for suffix in ("-wal", "-shm"):
            config.db_path.with_name(config.db_path.name + suffix).unlink(missing_ok=True)
        shutil.copy2(args.file, config.db_path)
        print("restored; previous database saved as .pre-restore")
        return 0

    if not port_free(config.host, config.port):
        print(port_busy_message(config.host, config.port), file=sys.stderr)
        return 1

    import uvicorn
    from .api.app import create_app
    from .storage import compact_if_needed
    compact_if_needed(config.db_path)
    print(f"CareerOS on http://{config.host}:{config.port}  (data: {config.home}, mode: {detect().label})")
    log_config = copy.deepcopy(uvicorn.config.LOGGING_CONFIG)
    log_config.setdefault("filters", {})["redact_oauth_query"] = {"()": OAuthAccessLogFilter}
    log_config["handlers"]["access"]["filters"] = ["redact_oauth_query"]
    # Railway (and most PaaS) terminate TLS at a proxy: trust X-Forwarded-Proto/For so request.url is https.
    forwarded = os.environ.get("CAREEROS_FORWARDED_ALLOW_IPS") or ("*" if detect().cloud else "127.0.0.1")
    uvicorn.run(create_app(config), host=config.host, port=config.port, log_level="info", log_config=log_config,
                proxy_headers=True, forwarded_allow_ips=forwarded)
    return 0


if __name__ == "__main__":
    sys.exit(main())
