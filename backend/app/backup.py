"""Encrypted backup helpers.

Backups are a gzipped tar of the archive, encrypted with Fernet
(AES-128-CBC + HMAC-SHA256, via the ``cryptography`` package).

Key resolution, in order:
1. ``BACKUP_ENCRYPTION_KEY`` env var (a Fernet key, base64 urlsafe).
2. A key file at ``<ARCHIVE_DIR>/backups/backup.key`` (0600), generated
   on first use if neither the env var nor the file exists. The
   ``backups/`` directory is excluded from the tar itself, so the key
   is never included in a backup.

Without the key, an encrypted backup cannot be restored — keep the
key file / env value safe, separately from the backup file.
"""
from __future__ import annotations

import os
import tarfile
import uuid
from pathlib import Path

from cryptography.fernet import Fernet, InvalidToken

from .config import ARCHIVE_DIR
from .storage import ensure_safe_path
from .timeutil import now_utc_naive


def _key_file_path() -> Path:
    return ARCHIVE_DIR / "backups" / "backup.key"


def get_backup_key() -> bytes:
    """Return the Fernet key bytes to use for backups (env first, else file)."""
    env_key = os.getenv("BACKUP_ENCRYPTION_KEY", "").strip()
    if env_key:
        # Validate early so a bad env value fails loudly, not at backup time.
        Fernet(env_key.encode())
        return env_key.encode()
    key_file = _key_file_path()
    if key_file.exists():
        key = key_file.read_bytes().strip()
        Fernet(key)  # validate
        return key
    key = Fernet.generate_key()
    key_file.parent.mkdir(parents=True, exist_ok=True)
    # Write atomically-ish and restrict permissions; do not overwrite.
    if not key_file.exists():
        key_file.write_bytes(key)
        try:
            os.chmod(key_file, 0o600)
        except OSError:
            pass
    return key


def _fernet() -> Fernet:
    return Fernet(get_backup_key())


def create_encrypted_backup() -> Path:
    """Create an encrypted backup tar.gz.enc of the archive (excluding backups/).

    Returns the path to the ``.tar.gz.enc`` file.
    """
    from .config import ARCHIVE_DIR as _archive_dir

    backup_dir = _archive_dir / "backups"
    backup_dir.mkdir(parents=True, exist_ok=True)
    timestamp = now_utc_naive().strftime("%Y%m%d-%H%M%S")
    plain_path = backup_dir / f".backup-{timestamp}.tar.gz.tmp"
    enc_path = backup_dir / f"backup-{timestamp}.tar.gz.enc"
    try:
        with tarfile.open(plain_path, "w:gz") as tar:
            for root, _, files in os.walk(_archive_dir):
                path_root = Path(root)
                relative_root = path_root.relative_to(_archive_dir)
                if relative_root.parts and relative_root.parts[0] == "backups":
                    continue
                for file_name in files:
                    file_path = path_root / file_name
                    tar.add(file_path, arcname=file_path.relative_to(_archive_dir))
        encrypted = _fernet().encrypt(plain_path.read_bytes())
        # Do not overwrite an existing encrypted backup.
        if enc_path.exists():
            raise FileExistsError(f"Refusing to overwrite existing backup: {enc_path}")
        enc_path.write_bytes(encrypted)
    finally:
        if plain_path.exists():
            plain_path.unlink()
    return enc_path


def decrypt_backup_file(enc_path: Path, dest_tar_path: Path | None = None) -> Path:
    """Decrypt an encrypted backup to a plain ``.tar.gz`` file.

    ``enc_path`` must be inside the archive directory. Returns ``dest_tar_path``
    (defaults to the encrypted path with ``.enc`` stripped).
    Raises ``ValueError`` if the file is not a valid encrypted backup / key is wrong.
    """
    safe = ensure_safe_path(Path(enc_path), [ARCHIVE_DIR])
    if dest_tar_path is None:
        dest_tar_path = Path(str(safe).removesuffix(".enc"))
    try:
        plain = _fernet().decrypt(safe.read_bytes())
    except InvalidToken as exc:
        raise ValueError(
            "Backup cannot be decrypted with the current BACKUP_ENCRYPTION_KEY / backup.key"
        ) from exc
    dest_tar_path.parent.mkdir(parents=True, exist_ok=True)
    dest_tar_path.write_bytes(plain)
    return dest_tar_path


def verify_backup(enc_path: Path) -> dict:
    """Decrypt a backup in memory and list its tar members. No files are restored."""
    safe = ensure_safe_path(Path(enc_path), [ARCHIVE_DIR])
    try:
        plain = _fernet().decrypt(safe.read_bytes())
    except InvalidToken as exc:
        raise ValueError(
            "Backup cannot be decrypted with the current BACKUP_ENCRYPTION_KEY / backup.key"
        ) from exc
    import io

    with tarfile.open(fileobj=io.BytesIO(plain), mode="r:gz") as tar:
        members = tar.getnames()
    return {"status": "ok", "encrypted": True, "algorithm": "Fernet", "members": members}


def restore_encrypted_backup(enc_path: Path) -> dict:
    """Verify, stage, snapshot, and restore an encrypted backup safely."""
    import io
    import shutil

    safe = ensure_safe_path(Path(enc_path), [ARCHIVE_DIR])
    verification = verify_backup(safe)

    restore_id = uuid.uuid4().hex
    staging = ARCHIVE_DIR / "backups" / f".restore-{restore_id}"
    staging.mkdir(parents=True, exist_ok=False)
    snapshot_dir = ARCHIVE_DIR / "backups" / f"pre-restore-{restore_id}"

    try:
        staged_archive = staging / "archive"
        staged_archive.mkdir()
        plain = _fernet().decrypt(safe.read_bytes())
        with tarfile.open(fileobj=io.BytesIO(plain), mode="r:gz") as tar:
            members = tar.getmembers()
            for member in members:
                member_path = (staged_archive / member.name).resolve()
                if staged_archive not in member_path.parents:
                    raise ValueError(f"Unsafe archive member: {member.name}")
                if member.issym() or member.islnk() or member.isdev():
                    raise ValueError(f"Unsupported archive member: {member.name}")
            tar.extractall(path=staged_archive, filter="data")

        live_db = ARCHIVE_DIR / "database" / "archive.db"
        snapshot_dir.mkdir(parents=True, exist_ok=False)
        snapshot_db = snapshot_dir / "archive.db"
        live_db_files: list[tuple[Path, Path]] = []
        for suffix in ("", "-wal", "-shm"):
            live_file = Path(str(live_db) + suffix)
            if live_file.exists():
                snapshot_file = snapshot_dir / live_file.name
                shutil.copy2(live_file, snapshot_file)
                live_db_files.append((live_file, snapshot_file))

        if not any(staged_archive.iterdir()):
            raise ValueError("Backup contains no restorable archive content")

        try:
            for source in staged_archive.rglob("*"):
                relative = source.relative_to(staged_archive)
                destination = (ARCHIVE_DIR / relative).resolve()
                if ARCHIVE_DIR not in destination.parents:
                    raise ValueError(f"Unsafe restore destination: {relative}")
                if source.is_dir():
                    destination.mkdir(parents=True, exist_ok=True)
                elif source.is_file():
                    destination.parent.mkdir(parents=True, exist_ok=True)
                    shutil.copy2(source, destination)
        except Exception:
            for live_file, snapshot_file in live_db_files:
                live_file.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(snapshot_file, live_file)
            raise

        return {
            "status": "restored",
            "encrypted": True,
            "members": verification["members"],
            "snapshot": str(snapshot_db),
            "restart_required": True,
        }
    finally:
        shutil.rmtree(staging, ignore_errors=True)
