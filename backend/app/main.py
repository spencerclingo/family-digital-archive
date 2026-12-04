from fastapi import BackgroundTasks, FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from pydantic import BaseModel

from .auth import COOKIE_NAME, router as auth_router, verify_session
from .database import init_db
from .imap_sync import sync_imap
from .attachment_pipeline import process_pending_attachments
from .storage import init_archive_directories
from .config import SYNC_INTERVAL_MINUTES
from .clean_api import router as api_router
from .sync_state import get_sync_state, set_error, set_finished, set_running
from apscheduler.schedulers.background import BackgroundScheduler

app = FastAPI(title="Family Digital Archive Backend")

PUBLIC_PATHS = {"/", "/openapi.json", "/docs", "/docs/oauth2-redirect", "/redoc", "/auth/login", "/auth/logout"}


@app.middleware("http")
async def require_family_session(request: Request, call_next):
    path = request.url.path
    if path in PUBLIC_PATHS:
        return await call_next(request)
    try:
        verify_session(request.cookies.get(COOKIE_NAME))
    except Exception:
        return JSONResponse(status_code=401, content={"detail": "Authentication required"})
    return await call_next(request)


app.add_middleware(
    CORSMiddleware,
    allow_origins=["http://localhost:5173", "http://127.0.0.1:5173"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

scheduler = BackgroundScheduler()


def _run_sync_job() -> dict:
    """Run a sync (and then pending-attachment processing) with progress tracking.

    Used by both POST /sync (background task) and the APScheduler job, so
    GET /sync/status reports real state in both cases. Attachment/OCR
    processing is scheduled here too — it used to run only inline in sync
    or on-demand via POST /attachments/reprocess, with no scheduled run.
    """
    # Resolve at call time (not import time) so test fixtures that reload
    # app.imap_sync / app.attachment_pipeline are respected.
    from importlib import import_module

    sync_imap_fn = import_module("app.imap_sync").sync_imap
    process_pending_fn = import_module("app.attachment_pipeline").process_pending_attachments
    if get_sync_state()["status"] == "running":
        return {"status": "already_running"}
    set_running()
    try:
        result = sync_imap_fn()
        synced = int(result.get("synced", 0) or 0)
        failed = int(result.get("failed", 0) or 0)
        highest_uid = int(result.get("highest_uid", 0) or 0)
        set_finished(synced=synced, failed=failed, highest_uid=highest_uid)
        # Process any attachments that still need thumbnails / OCR.
        # Errors here are logged inside process_pending_attachments and
        # must not turn a successful sync into a failed one.
        try:
            process_pending_fn()
        except Exception:
            pass
        return result
    except Exception as exc:  # noqa: BLE001 - report as sync error state
        set_error(str(exc))
        raise


@app.on_event("startup")
def startup_event() -> None:
    from .config import validate_auth_config

    validate_auth_config()
    init_archive_directories()
    init_db()
    scheduler.add_job(_run_sync_job, "interval", minutes=SYNC_INTERVAL_MINUTES, id="sync_job", replace_existing=True)
    scheduler.start()


@app.on_event("shutdown")
def shutdown_event() -> None:
    if scheduler.running:
        scheduler.shutdown(wait=False)


app.include_router(api_router)
app.include_router(auth_router)


@app.get("/")
def root() -> dict:
    return {"status": "ok", "message": "Family Digital Archive backend is running."}


@app.post("/sync", status_code=202)
def trigger_sync(background_tasks: BackgroundTasks) -> dict:
    """Start a sync in the background and return immediately.

    Poll GET /sync/status for real progress. Returns 409-style payload
    if a sync is already running.
    """
    if get_sync_state()["status"] == "running":
        return {"status": "already_running", "result": get_sync_state()}
    background_tasks.add_task(_run_sync_job)
    return {"status": "started", "result": get_sync_state()}


@app.post("/attachments/reprocess")
def reprocess_attachments() -> dict:
    from importlib import import_module

    result = import_module("app.attachment_pipeline").process_pending_attachments()
    return {"status": "ok", "result": result}


class ResetDatabaseRequest(BaseModel):
    confirm: str


_RESET_CONTENT_DIRS = ("emails", "attachments", "thumbnails", "ocr")


def _clear_reset_content_dirs() -> list[str]:
    """Delete the contents of the per-email content directories.

    Called by POST /admin/reset-database after the encrypted backup is
    verified, the DB snapshot is taken, and the empty DB is re-initialised.
    Without this, the resync re-fetches every UID and _save_raw_eml()
    refuses to overwrite the still-present .eml.gz files, so every mail
    is skipped and the DB stays empty (live bug, Dec 2026). Only the four
    content directories are cleared; backups/ (which holds the encrypted
    backup just created) and database/ (which holds the snapshot) are
    never touched. The directories themselves are kept, so the sync can
    write into them immediately.
    """
    import shutil

    from .config import ARCHIVE_DIR

    archive_root = ARCHIVE_DIR.resolve()
    cleared: list[str] = []
    for name in _RESET_CONTENT_DIRS:
        subdir = (archive_root / name).resolve()
        if subdir == archive_root or archive_root not in subdir.parents:
            raise ValueError(f"Refusing to clear directory outside the archive: {subdir}")
        if subdir.is_symlink() or not subdir.is_dir():
            continue
        for child in list(subdir.iterdir()):
            if child.is_symlink() or child.is_file():
                child.unlink()
            elif child.is_dir():
                shutil.rmtree(child)
        cleared.append(name)
    return cleared


@app.post("/admin/reset-database")
def reset_database(background_tasks: BackgroundTasks, request: ResetDatabaseRequest | None = None) -> dict:
    from fastapi import HTTPException
    from pathlib import Path
    import shutil

    if get_sync_state()["status"] == "running":
        raise HTTPException(status_code=409, detail="Cannot reset while a sync is running")
    if request is None:
        raise HTTPException(status_code=400, detail="Confirmation text must be RESET")
    if request.confirm != "RESET":
        raise HTTPException(status_code=400, detail="Confirmation text must be RESET")

    db_path = None
    snapshot_dir = None
    scheduler_paused = False
    try:
        from .backup import create_encrypted_backup, verify_backup
        from .database import engine, init_db
        from .config import DEFAULT_DATABASE_PATH

        backup_path = create_encrypted_backup()
        verification = verify_backup(backup_path)
        if verification.get("status") != "ok":
            raise HTTPException(status_code=500, detail="Encrypted backup verification failed")

        db_path = Path(DEFAULT_DATABASE_PATH)
        if not db_path.exists():
            raise HTTPException(status_code=500, detail="Database file was not found")

        timestamp = __import__("datetime").datetime.utcnow().strftime("%Y%m%d-%H%M%S-%f")
        snapshot_dir = db_path.parent / "pre-reset" / timestamp
        snapshot_dir.mkdir(parents=True, exist_ok=False)
        for suffix in ("", "-wal", "-shm"):
            source = Path(str(db_path) + suffix)
            if source.exists():
                shutil.copy2(source, snapshot_dir / source.name)

        if scheduler.running:
            scheduler.pause()
            scheduler_paused = True
        engine.dispose()
        for suffix in ("", "-wal", "-shm"):
            candidate = Path(str(db_path) + suffix)
            if candidate.exists():
                candidate.unlink()

        try:
            init_db()
        except Exception:
            for suffix in ("", "-wal", "-shm"):
                snapshot = snapshot_dir / (db_path.name + suffix)
                if snapshot.exists():
                    db_path.parent.mkdir(parents=True, exist_ok=True)
                    shutil.copy2(snapshot, Path(str(db_path) + suffix))
            raise

        # Clear the saved email/attachment files now that the backup is
        # verified, the DB snapshot is taken, and the empty DB exists.
        # Clearing before init_db() would leave DB rows pointing at
        # missing files if init_db() failed and the snapshot was restored;
        # clearing here keeps the rollback above consistent. If clearing
        # itself fails, the 500 below leaves an empty DB with the old
        # files still on disk, and retrying the reset is safe.
        cleared_dirs = _clear_reset_content_dirs()

        set_finished(synced=0, failed=0, highest_uid=0)
        background_tasks.add_task(_run_sync_job)
        return {
            "status": "reset",
            "backup_path": str(backup_path),
            "snapshot": str(snapshot_dir),
            "cleared_directories": cleared_dirs,
            "sync_status": get_sync_state(),
        }
    except HTTPException:
        raise
    except Exception as exc:
        raise HTTPException(status_code=500, detail=f"Database reset failed: {exc}") from exc
    finally:
        if scheduler_paused:
            scheduler.resume()
