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
import shutil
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


def list_backups() -> list[dict]:
    """List the encrypted backups in <ARCHIVE_DIR>/backups/.

    Only ``backup-*.tar.gz.enc`` files are listed — never backup.key,
    pre-restore snapshots, staging directories, or temp files — so the
    UI can offer restores without the user typing a filename.
    """
    from datetime import datetime, timezone

    backup_dir = ARCHIVE_DIR / "backups"
    if not backup_dir.is_dir():
        return []
    listed = []
    for path in sorted(
        backup_dir.glob("backup-*.tar.gz.enc"),
        key=lambda p: p.stat().st_mtime,
        reverse=True,
    ):
        stat = path.stat()
        listed.append(
            {
                "name": path.name,
                "backup_path": str(path),
                "size_bytes": stat.st_size,
                "modified": datetime.fromtimestamp(stat.st_mtime, tz=timezone.utc).isoformat(),
            }
        )
    return listed


def _pause_scheduler() -> bool:
    """Pause the background sync scheduler if it is running.

    The scheduler lives in app.main (imported lazily to avoid a circular
    import: main imports the API router, which imports this module).
    Returns True only if the scheduler was running and is now paused.
    """
    try:
        from .main import scheduler
    except Exception:
        return False
    if scheduler.running:
        scheduler.pause()
        return True
    return False


def _resume_scheduler() -> None:
    try:
        from .main import scheduler
    except Exception:
        return
    if scheduler.running:
        scheduler.resume()


def _max_restored_uid() -> int:
    """Highest Gmail UID in the (just restored) database, as an int."""
    from .database import SessionLocal
    from .models import Email

    with SessionLocal() as db:
        uids = [int(uid) for (uid,) in db.query(Email.gmail_uid).all() if str(uid).isdigit()]
        return max(uids, default=0)


def _reload_database_after_restore() -> int:
    """Hot-reload the database after its files were replaced on disk.

    Disposes the SQLAlchemy engine (closing pooled connections that still
    point at the pre-restore DB file), re-initialises the schema/FTS
    triggers on the restored file, and resets the in-memory sync state
    from the restored DB's highest UID. Returns that UID.
    """
    from .database import engine, init_db
    from .sync_state import reset_after_restore

    engine.dispose()
    init_db()
    highest_uid = _max_restored_uid()
    reset_after_restore(highest_uid=highest_uid)
    return highest_uid


def _delete_live_db_files(live_db: Path) -> None:
    """Delete archive.db and its WAL/SHM as a set.

    A stale WAL/SHM from the pre-restore DB must not survive alongside a
    restored DB file — the pair would be inconsistent.
    """
    for suffix in ("", "-wal", "-shm"):
        live_file = Path(str(live_db) + suffix)
        if live_file.exists():
            live_file.unlink()


def _restore_snapshot_files(live_db: Path, live_db_files: list[tuple[Path, Path]]) -> None:
    """Put the pre-restore snapshot DB files back as a set."""
    _delete_live_db_files(live_db)
    for live_file, snapshot_file in live_db_files:
        live_file.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(snapshot_file, live_file)


def restore_encrypted_backup(enc_path: Path) -> dict:
    """Verify, stage, snapshot, restore, and hot-reload a backup.

    No process restart is required afterwards: the scheduler is paused,
    the engine is disposed before the live DB files are replaced (so no
    pooled connection keeps reading the old file), the restored DB is
    re-initialised, and the sync state is reset from the restored DB.
    On any failure after the files are replaced, the DB files are rolled
    back from the pre-restore snapshot and hot-reloaded again, so the
    backend never serves a half-restored DB.
    """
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

        # Only replace the live DB files as a set if the backup actually
        # contains a database; otherwise the live DB is left untouched.
        has_restored_db = (staged_archive / "database" / "archive.db").is_file()

        scheduler_paused = False
        try:
            scheduler_paused = _pause_scheduler()
            # Dispose pooled connections BEFORE the DB files are replaced,
            # or they keep serving the pre-restore database from the old
            # (now unlinked) file.
            from .database import engine

            engine.dispose()
            if has_restored_db:
                _delete_live_db_files(live_db)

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
                _restore_snapshot_files(live_db, live_db_files)
                raise

            # Hot-reload: reopen the restored DB and reset sync state.
            # If this fails, roll the DB files back to the snapshot and
            # reload that, so the backend serves the pre-restore DB.
            try:
                highest_uid = _reload_database_after_restore()
            except Exception as exc:
                _restore_snapshot_files(live_db, live_db_files)
                try:
                    _reload_database_after_restore()
                except Exception as reload_exc:
                    raise RuntimeError(
                        "Restore hot-reload failed and the pre-restore snapshot "
                        f"could not be reloaded either ({reload_exc}); restart the "
                        "backend to recover"
                    ) from reload_exc
                raise RuntimeError(
                    "Restore hot-reload failed; database rolled back to the "
                    f"pre-restore snapshot: {exc}"
                ) from exc
        finally:
            if scheduler_paused:
                _resume_scheduler()

        return {
            "status": "restored",
            "encrypted": True,
            "members": verification["members"],
            "snapshot": str(snapshot_db),
            "restart_required": False,
            "highest_uid": highest_uid,
        }
    finally:
        shutil.rmtree(staging, ignore_errors=True)
