from __future__ import annotations

import hashlib
from pathlib import Path
from typing import Iterable

from .config import ARCHIVE_DIR

ARCHIVE_SUBDIRS = [
    "emails",
    "attachments",
    "thumbnails",
    "ocr",
    "database",
    "logs",
    "backups",
]


def init_archive_directories() -> None:
    ARCHIVE_DIR.mkdir(parents=True, exist_ok=True)
    for subdir in ARCHIVE_SUBDIRS:
        (ARCHIVE_DIR / subdir).mkdir(parents=True, exist_ok=True)


def compute_sha256(data: bytes) -> str:
    digest = hashlib.sha256()
    digest.update(data)
    return digest.hexdigest()


def safe_write_bytes(path: Path, data: bytes) -> Path:
    if path.exists():
        raise FileExistsError(f"Refusing to overwrite existing archive file: {path}")
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(data)
    return path


def ensure_safe_path(path: Path, allowed_roots: Iterable[Path]) -> Path:
    resolved = path.resolve()
    for root in allowed_roots:
        if resolved == root.resolve() or resolved.is_relative_to(root.resolve()):
            return resolved
    raise ValueError(f"Path {path} is outside allowed roots")
