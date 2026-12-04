"""In-memory sync progress state.

POST /sync runs the IMAP sync in a background task; GET /sync/status
reports this state instead of a hardcoded "idle". State is process-local
— a restart resets it to idle with no last-sync info (counts are then
derived from the database by the API layer).
"""
from __future__ import annotations

import threading
from datetime import datetime

_lock = threading.Lock()
_state: dict = {
    "status": "idle",  # idle | running | error
    "started_at": None,
    "finished_at": None,
    "processed": 0,
    "synced": 0,
    "failed": 0,
    "highest_uid": 0,
    "last_error": None,
    "last_sync": None,
}


def get_sync_state() -> dict:
    with _lock:
        return dict(_state)


def set_running() -> None:
    with _lock:
        _state.update(
            {
                "status": "running",
                "started_at": datetime.utcnow().isoformat(),
                "finished_at": None,
                "processed": 0,
                "synced": 0,
                "failed": 0,
                "last_error": None,
            }
        )


def set_progress(*, processed: int, synced: int, failed: int, highest_uid: int) -> None:
    with _lock:
        _state.update(
            {
                "processed": processed,
                "synced": synced,
                "failed": failed,
                "highest_uid": highest_uid,
            }
        )


def set_finished(*, synced: int, failed: int, highest_uid: int) -> None:
    now = datetime.utcnow().isoformat()
    with _lock:
        _state.update(
            {
                "status": "idle",
                "finished_at": now,
                "last_sync": now,
                "synced": synced,
                "failed": failed,
                "highest_uid": highest_uid,
                "last_error": None,
            }
        )


def set_error(error: str) -> None:
    now = datetime.utcnow().isoformat()
    with _lock:
        _state.update(
            {
                "status": "error",
                "finished_at": now,
                "last_error": error,
            }
        )
