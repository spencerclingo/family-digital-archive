from fastapi import FastAPI

from .database import init_db
from .imap_sync import sync_imap
from .attachment_pipeline import process_pending_attachments
from .storage import init_archive_directories
from .config import SYNC_INTERVAL_MINUTES
from .api import router as api_router
from apscheduler.schedulers.background import BackgroundScheduler

app = FastAPI(title="Family Digital Archive Backend")

scheduler = BackgroundScheduler()

@app.on_event("startup")
def startup_event() -> None:
    init_archive_directories()
    init_db()
    scheduler.add_job(sync_imap, "interval", minutes=SYNC_INTERVAL_MINUTES, id="sync_job", replace_existing=True)
    scheduler.start()

@app.on_event("shutdown")
def shutdown_event() -> None:
    if scheduler.running:
        scheduler.shutdown(wait=False)

app.include_router(api_router)

@app.get("/")
def root() -> dict:
    return {"status": "ok", "message": "Family Digital Archive backend is running."}

@app.post("/sync")
def trigger_sync() -> dict:
    result = sync_imap()
    return {"status": "ok", "result": result}

@app.post("/attachments/reprocess")
def reprocess_attachments() -> dict:
    result = process_pending_attachments()
    return {"status": "ok", "result": result}
