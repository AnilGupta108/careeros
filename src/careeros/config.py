from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path


@dataclass(frozen=True)
class Config:
    home: Path
    host: str
    port: int
    google_oauth_client_id: str = ""
    microsoft_oauth_client_id: str = ""
    mail_redirect_base: str = ""

    @property
    def db_path(self) -> Path:
        return self.home / "careeros.db"

    @property
    def key_path(self) -> Path:
        return self.home / "secret.key"

    @property
    def backup_dir(self) -> Path:
        return self.home / "backups"

    @property
    def log_path(self) -> Path:
        return self.home / "logs" / "careeros.log"

    def ensure_dirs(self) -> None:
        for path in (self.home, self.backup_dir, self.log_path.parent):
            path.mkdir(parents=True, exist_ok=True)


def load_config() -> Config:
    home = Path(os.environ.get("CAREEROS_HOME") or Path.cwd() / "data").resolve()
    port = int(os.environ.get("CAREEROS_PORT") or os.environ.get("PORT") or "8765")
    return Config(
        home=home,
        host=os.environ.get("CAREEROS_HOST") or ("0.0.0.0" if os.environ.get("PORT") else "127.0.0.1"),
        port=port,
        google_oauth_client_id=os.environ.get("CAREEROS_GOOGLE_CLIENT_ID", ""),
        microsoft_oauth_client_id=os.environ.get("CAREEROS_MICROSOFT_CLIENT_ID", ""),
        mail_redirect_base=os.environ.get("CAREEROS_MAIL_REDIRECT_BASE", f"http://127.0.0.1:{port}"),
    )
