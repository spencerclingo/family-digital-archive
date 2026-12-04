from __future__ import annotations

import os
from pathlib import Path
from typing import Final

BASE_DIR: Final[Path] = Path(__file__).resolve().parent.parent
ARCHIVE_DIR: Final[Path] = Path(os.getenv("ARCHIVE_DIR", "/archive"))

DEFAULT_DATABASE_PATH: Final[Path] = ARCHIVE_DIR / "database" / "archive.db"
DATABASE_URL: Final[str] = os.getenv(
    "DATABASE_URL",
    f"sqlite:///{DEFAULT_DATABASE_PATH.as_posix()}",
)
GMAIL_EMAIL: Final[str] = os.getenv("GMAIL_EMAIL", "archive.clingo@gmail.com")
GMAIL_APP_PASSWORD: Final[str] = os.getenv("GMAIL_APP_PASSWORD", "replace-me")
GMAIL_IMAP_HOST: Final[str] = os.getenv("GMAIL_IMAP_HOST", "imap.gmail.com")
GMAIL_IMAP_PORT: Final[int] = int(os.getenv("GMAIL_IMAP_PORT", "993"))
GMAIL_IMAP_FOLDER: Final[str] = os.getenv("GMAIL_IMAP_FOLDER", "INBOX")
SYNC_INTERVAL_MINUTES: Final[int] = int(os.getenv("SYNC_INTERVAL_MINUTES", "1440"))
JWT_SECRET: Final[str] = os.getenv("JWT_SECRET", "replace-me-with-a-secure-random-string")
FAMILY_PASSWORD: Final[str] = os.getenv("FAMILY_PASSWORD", "")
FAMILY_PASSWORD_HASH: Final[str] = os.getenv("FAMILY_PASSWORD_HASH", "").strip()
HTTPS_ONLY_COOKIES: Final[bool] = os.getenv("HTTPS_ONLY_COOKIES", "false").strip().lower() in {"1", "true", "yes"}
# Fernet key for encrypted backups (POST /backup). Generate with:
#   python -c "from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())"
# If unset, the backup module generates a key on first use and stores it at
# <ARCHIVE_DIR>/backups/backup.key (0600, excluded from backups themselves).
# That key must be kept safe — without it, encrypted backups cannot be restored.
BACKUP_ENCRYPTION_KEY: Final[str] = os.getenv("BACKUP_ENCRYPTION_KEY", "")

DEFAULT_JWT_SECRET = "replace-me-with-a-secure-random-string"


def validate_auth_config() -> None:
    missing: list[str] = []
    if not FAMILY_PASSWORD and not FAMILY_PASSWORD_HASH:
        missing.append("FAMILY_PASSWORD or FAMILY_PASSWORD_HASH")
    if not JWT_SECRET or JWT_SECRET == DEFAULT_JWT_SECRET:
        missing.append("JWT_SECRET")
    if missing:
        raise RuntimeError("Fail closed: required authentication configuration is missing or invalid: " + ", ".join(missing))
