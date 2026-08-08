from __future__ import annotations

import os
from pathlib import Path
from typing import Final

BASE_DIR: Final[Path] = Path(__file__).resolve().parent.parent
ARCHIVE_DIR: Final[Path] = BASE_DIR.parent / "archive"

DEFAULT_DATABASE_PATH: Final[Path] = ARCHIVE_DIR / "database" / "archive.db"
DATABASE_URL: Final[str] = os.getenv(
    "DATABASE_URL",
    f"sqlite:///{DEFAULT_DATABASE_PATH.as_posix()}",
)
GMAIL_EMAIL: Final[str] = os.getenv("GMAIL_EMAIL", "archive.clingo@gmail.com")
GMAIL_APP_PASSWORD: Final[str] = os.getenv("GMAIL_APP_PASSWORD", "replace-me")
JWT_SECRET: Final[str] = os.getenv("JWT_SECRET", "replace-me-with-a-secure-random-string")
