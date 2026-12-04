from fastapi import BackgroundTasks, FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse

from .auth import COOKIE_NAME, router as auth_router, verify_session
from .database import init_db
from .imap_sync import sync_imap
from .attachment_pipeline import process_pending_attachments
from .storage import init_archive_directories
from .config import SYNC_INTERVAL_MINUTES
from .api import router as api_router
from .sync_state import get_sync_state, set_error, set_finished, set_running
from apscheduler.schedulers.background import BackgroundScheduler

app = FastAPI(title="Family Digital Archive Backend")

PUBLIC_PATHS = {"/", "/openapi.json", "/docs", "/docs/oauth2-redirect", "/redoc"}


@app.middleware("http")
async def require_family_session(request: Request, call_next):
    path = request.url.path
    from .config import FAMILY_PASSWORD
    if not FAMILY_PASSWORD:
        return await call_next(request)
    if path in PUBLIC_PATHS or path.startswith("/auth/"):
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
