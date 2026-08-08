from fastapi import FastAPI

from .database import init_db
from .storage import init_archive_directories

app = FastAPI(title="Family Digital Archive Backend")

init_archive_directories()
init_db()

@app.get("/")
def root() -> dict:
    return {"status": "ok", "message": "Family Digital Archive backend is running."}
