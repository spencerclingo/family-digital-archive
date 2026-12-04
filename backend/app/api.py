from __future__ import annotations

import os
import re
from datetime import datetime
from pathlib import Path
from typing import Generator

from fastapi import APIRouter, Depends, HTTPException, Query
from fastapi.responses import FileResponse
from pydantic import BaseModel
from sqlalchemy import text
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from .backup import create_encrypted_backup, restore_encrypted_backup, verify_backup
from .config import ARCHIVE_DIR
from .database import SessionLocal
from .models import Attachment, DeletedEmail, Email, Tag
from .storage import ensure_safe_path
from .sync_state import get_sync_state
from .timeutil import iso_utc, to_utc_naive

router = APIRouter()

MAX_PER_PAGE = 100


def get_db() -> Generator[Session, None, None]:
    with SessionLocal() as session:
        yield session


def _normalize_query(query: str) -> str:
    return query.replace('"', ' ').strip()


def _fts_query(query: str) -> str:
    """Build a safe FTS5 MATCH query from raw user input.

    FTS5 treats characters such as ``-``, ``*``, ``^``, ``(``, ``)`` and
    ``:`` as query syntax, so passing a hyphenated query like
    ``archive-test`` straight to MATCH makes SQLite raise
    ``no such column: test`` and the endpoint returns a 500. Split the
    input into plain alphanumeric terms and join them with spaces
    (implicit AND in FTS5), e.g. ``archive-sync-test-2026-12-04`` becomes
    ``archive sync test 2026 12 04``. Returns "" when there are no terms.
    """
    terms = re.findall(r"\w+", query, flags=re.UNICODE)
    return " ".join(terms)


def _serialize_attachment_summary(attachment: Attachment) -> dict[str, object]:
    return {
        "id": attachment.id,
        "filename": attachment.filename,
        "extension": attachment.extension,
        "mime_type": attachment.mime_type,
        "size": attachment.size,
        "sha256": attachment.sha256,
        "thumbnail_path": attachment.thumbnail_path,
        "extracted_text": attachment.extracted_text,
        "email_id": attachment.email_id,
        "download_url": f"/attachments/{attachment.id}",
    }


def _serialize_email_summary(email: Email) -> dict[str, object]:
    return {
        "id": email.id,
        "gmail_uid": email.gmail_uid,
        "gmail_message_id": email.gmail_message_id,
        "subject": email.subject,
        "sender": email.sender,
        "recipients": email.recipients,
        "forwarded_by": email.forwarded_by,
        "date_sent": iso_utc(email.date_sent),
        "archived_date": iso_utc(email.archived_date),
        "folder": email.folder,
        "attachment_count": len(email.attachments),
        "tags": [tag.name for tag in email.tags],
    }


def _serialize_email_detail(email: Email) -> dict[str, object]:
    result = _serialize_email_summary(email)
    result.update(
        {
            "body_text": email.body_text,
            "body_html": email.body_html,
            "eml_path": email.eml_path,
            "hash": email.hash,
            "attachments": [_serialize_attachment_summary(item) for item in email.attachments],
        }
    )
    return result


def _search_email_ids(session: Session, query: str) -> list[int]:
    normalized = _normalize_query(query)
    fts_query = _fts_query(query)
    email_ids: set[int] = set()
    if fts_query:
        try:
            result = session.execute(
                text("SELECT rowid FROM email_fts WHERE email_fts MATCH :query"),
                {"query": fts_query},
            )
            email_ids.update([row[0] for row in result.fetchall()])
        except SQLAlchemyError:
            # A MATCH failure must never become a 500; treat it as no
            # FTS matches and fall through to the tag search below.
            session.rollback()
    if normalized:
        try:
            tag_result = session.execute(
                text(
                    "SELECT DISTINCT e.id "
                    "FROM emails e "
                    "JOIN email_tag_association eta ON eta.email_id = e.id "
                    "JOIN tags t ON t.id = eta.tag_id "
                    "WHERE lower(t.name) LIKE lower(:tag_like)"
                ),
                {"tag_like": f"%{normalized}%"},
            )
            email_ids.update([row[0] for row in tag_result.fetchall()])
        except SQLAlchemyError:
            session.rollback()
    return list(email_ids)


def _search_attachment_ids(session: Session, query: str) -> list[int]:
    fts_query = _fts_query(query)
    attachment_ids: set[int] = set()
    if fts_query:
        try:
            result = session.execute(
                text("SELECT rowid FROM attachment_fts WHERE attachment_fts MATCH :query"),
                {"query": fts_query},
            )
            attachment_ids.update([row[0] for row in result.fetchall()])
        except SQLAlchemyError:
            # A MATCH failure must never become a 500; treat it as no matches.
            session.rollback()
    return list(attachment_ids)


def _compute_storage_bytes() -> int:
    total = 0
    for root, _, files in os.walk(ARCHIVE_DIR):
        for file_name in files:
            file_path = Path(root) / file_name
            total += file_path.stat().st_size
    return total


def _format_storage_bytes(value: int) -> str:
    for unit in ["B", "KB", "MB", "GB", "TB"]:
        if value < 1024.0:
            return f"{value:.1f} {unit}"
        value /= 1024.0
    return f"{value:.1f} PB"


def _highest_uid_numeric(session: Session) -> int:
    # gmail_uid is String(255); order numerically in Python, not lexicographically.
    highest = 0
    for (uid,) in session.query(Email.gmail_uid).all():
        try:
            value = int(uid)
        except (TypeError, ValueError):
            continue
        if value > highest:
            highest = value
    return highest


def _apply_email_filters(query_builder, *, date_from=None, date_to=None, tag=None, mime_type=None):
    # date_from/date_to may arrive aware (the frontend sends ISO with Z)
    # while Email.date_sent is stored naive UTC; normalise first so the
    # comparison is UTC-to-UTC instead of aware-to-naive.
    if date_from is not None:
        query_builder = query_builder.filter(Email.date_sent >= to_utc_naive(date_from))
    if date_to is not None:
        query_builder = query_builder.filter(Email.date_sent <= to_utc_naive(date_to))
    if tag:
        query_builder = query_builder.filter(Email.tags.any(Tag.name.ilike(f"%{tag}%")))
    if mime_type:
        query_builder = query_builder.filter(
            Email.attachments.any(Attachment.mime_type.ilike(f"%{mime_type}%"))
        )
    return query_builder


class TagCreateRequest(BaseModel):
    name: str
    email_ids: list[int] | None = None


@router.get("/emails")
def list_emails(
    page: int = Query(1, ge=1),
    per_page: int = Query(20, ge=1, le=MAX_PER_PAGE),
    q: str | None = Query(None, alias="query"),
    sender: str | None = None,
    recipient: str | None = None,
    folder: str | None = None,
    has_attachments: bool | None = None,
    date_from: datetime | None = Query(None, description="Filter date_sent >= this ISO datetime"),
    date_to: datetime | None = Query(None, description="Filter date_sent <= this ISO datetime"),
    tag: str | None = Query(None, description="Filter by tag name (substring, case-insensitive)"),
    mime_type: str | None = Query(None, description="Filter by attachment MIME type (substring)"),
    db: Session = Depends(get_db),
) -> dict:
    query_builder = db.query(Email).filter(Email.deleted_at.is_(None))
    if q:
        email_ids = _search_email_ids(db, q)
        if not email_ids:
            return {"page": page, "per_page": per_page, "total": 0, "emails": []}
        query_builder = query_builder.filter(Email.id.in_(email_ids))
    if sender:
        query_builder = query_builder.filter(Email.sender.ilike(f"%{sender}%"))
    if recipient:
        query_builder = query_builder.filter(Email.recipients.ilike(f"%{recipient}%"))
    if folder:
        query_builder = query_builder.filter(Email.folder == folder)
    if has_attachments is not None:
        if has_attachments:
            query_builder = query_builder.filter(Email.attachments.any())
        else:
            query_builder = query_builder.filter(~Email.attachments.any())
    query_builder = _apply_email_filters(
        query_builder, date_from=date_from, date_to=date_to, tag=tag, mime_type=mime_type
    )
    total = query_builder.count()
    emails = (
        query_builder.order_by(Email.date_sent.desc())
        .offset((page - 1) * per_page)
        .limit(per_page)
        .all()
    )
    return {
        "page": page,
        "per_page": per_page,
        "total": total,
        "emails": [_serialize_email_summary(email) for email in emails],
    }


@router.get("/emails/{email_id}/download")
def download_email(email_id: int, db: Session = Depends(get_db)) -> FileResponse:
    """Return the stored .eml.gz blob for an email, as documented in API.md."""
    email = db.get(Email, email_id)
    if not email:
        raise HTTPException(status_code=404, detail="Email not found")
    file_path = Path(email.eml_path)
    safe_path = ensure_safe_path(file_path, [ARCHIVE_DIR])
    if not safe_path.exists():
        raise HTTPException(status_code=404, detail="Email file not found")
    return FileResponse(
        safe_path,
        media_type="application/gzip",
        filename=safe_path.name,
        headers={"Content-Disposition": f'attachment; filename="{safe_path.name}"'},
    )


@router.get("/emails/{email_id}")
def get_email(email_id: int, db: Session = Depends(get_db)) -> dict:
    email = db.get(Email, email_id)
    if not email or email.deleted_at is not None:
        raise HTTPException(status_code=404, detail="Email not found")
    return _serialize_email_detail(email)


@router.get("/attachments/{attachment_id}/details")
def get_attachment_details(attachment_id: int, db: Session = Depends(get_db)) -> dict:
    attachment = db.get(Attachment, attachment_id)
    if not attachment:
        raise HTTPException(status_code=404, detail="Attachment not found")
    return _serialize_attachment_summary(attachment)


@router.get("/attachments/{attachment_id}")
def download_attachment(attachment_id: int, db: Session = Depends(get_db)) -> FileResponse:
    attachment = db.get(Attachment, attachment_id)
    if not attachment:
        raise HTTPException(status_code=404, detail="Attachment not found")
    file_path = Path(attachment.file_path)
    safe_path = ensure_safe_path(file_path, [ARCHIVE_DIR])
    if not safe_path.exists():
        raise HTTPException(status_code=404, detail="Attachment file not found")
    return FileResponse(
        safe_path,
        media_type=attachment.mime_type,
        filename=attachment.filename,
        content_disposition_type="attachment",
    )


@router.get("/attachments/{attachment_id}/preview")
def preview_attachment(attachment_id: int, db: Session = Depends(get_db)) -> FileResponse:
    attachment = db.get(Attachment, attachment_id)
    if not attachment:
        raise HTTPException(status_code=404, detail="Attachment not found")
    file_path = Path(attachment.file_path)
    safe_path = ensure_safe_path(file_path, [ARCHIVE_DIR])
    if not safe_path.exists():
        raise HTTPException(status_code=404, detail="Attachment file not found")
    return FileResponse(safe_path, media_type=attachment.mime_type)


@router.get("/attachments/{attachment_id}/thumbnail")
def download_attachment_thumbnail(attachment_id: int, db: Session = Depends(get_db)) -> FileResponse:
    attachment = db.get(Attachment, attachment_id)
    if not attachment:
        raise HTTPException(status_code=404, detail="Attachment not found")
    if not attachment.thumbnail_path:
        raise HTTPException(status_code=404, detail="Thumbnail not found")
    thumbnail_path = Path(attachment.thumbnail_path)
    safe_path = ensure_safe_path(thumbnail_path, [ARCHIVE_DIR])
    if not safe_path.exists():
        raise HTTPException(status_code=404, detail="Thumbnail file not found")
    return FileResponse(safe_path, media_type="image/png", filename=safe_path.name)


@router.get("/search")
def search_archive(
    q: str = Query(..., min_length=1),
    search_type: str = Query("all", pattern="^(all|email|attachment)$"),
    page: int = Query(1, ge=1),
    per_page: int = Query(20, ge=1, le=MAX_PER_PAGE),
    date_from: datetime | None = Query(None),
    date_to: datetime | None = Query(None),
    tag: str | None = Query(None),
    mime_type: str | None = Query(None),
    has_attachments: bool | None = Query(None),
    db: Session = Depends(get_db),
) -> dict:
    response: dict[str, object] = {"query": q, "type": search_type}
    if search_type in {"all", "email"}:
        email_ids = _search_email_ids(db, q)
        if email_ids:
            email_query = db.query(Email).filter(Email.deleted_at.is_(None)).filter(Email.id.in_(email_ids))
            email_query = _apply_email_filters(
                email_query, date_from=date_from, date_to=date_to, tag=tag, mime_type=mime_type
            )
            if has_attachments is not None:
                if has_attachments:
                    email_query = email_query.filter(Email.attachments.any())
                else:
                    email_query = email_query.filter(~Email.attachments.any())
            emails = (
                email_query.order_by(Email.date_sent.desc())
                .offset((page - 1) * per_page)
                .limit(per_page)
                .all()
            )
        else:
            emails = []
        email_total = email_query.count() if email_ids else 0
        response["email_total"] = email_total
        response["emails"] = [_serialize_email_summary(email) for email in emails]
    if search_type in {"all", "attachment"}:
        attachment_ids = _search_attachment_ids(db, q)
        if attachment_ids:
            attachment_query = db.query(Attachment).join(Email, Attachment.email_id == Email.id).filter(
                Email.deleted_at.is_(None)
            )
            if mime_type:
                attachment_query = attachment_query.filter(
                    Attachment.mime_type.ilike(f"%{mime_type}%")
                )
            attachments = (
                attachment_query.order_by(Attachment.id.desc())
                .offset((page - 1) * per_page)
                .limit(per_page)
                .all()
            )
        else:
            attachments = []
        attachment_total = attachment_query.count() if attachment_ids else 0
        response["attachment_total"] = attachment_total
        response["attachments"] = [_serialize_attachment_summary(attachment) for attachment in attachments]
    return response


@router.get("/sync/status")
def get_sync_status(db: Session = Depends(get_db)) -> dict:
    email_count = db.query(Email).filter(Email.deleted_at.is_(None)).count()
    attachment_count = db.query(Attachment).count()
    highest_uid = _highest_uid_numeric(db)
    state = get_sync_state()
    # DB-derived last_sync is a fallback when the process has restarted
    # and in-memory state was reset.
    last = db.query(Email).order_by(Email.archived_date.desc()).first()
    last_sync = iso_utc(state.get("last_sync")) or iso_utc(last.archived_date if last else None)
    return {
        "status": state["status"],
        "started_at": iso_utc(state["started_at"]),
        "finished_at": iso_utc(state["finished_at"]),
        "processed": state["processed"],
        "synced": state["synced"],
        "failed": state["failed"],
        "last_error": state["last_error"],
        "last_sync": last_sync,
        # In-memory state and the DB should agree after a real sync;
        # take the max so a state-only test / a DB row deleted after
        # a sync does not hide the higher value.
        "highest_uid": max(int(state.get("highest_uid") or 0), highest_uid),
        "email_count": email_count,
        "attachment_count": attachment_count,
    }


@router.get("/stats")
def get_stats(db: Session = Depends(get_db)) -> dict:
    email_count = db.query(Email).filter(Email.deleted_at.is_(None)).count()
    attachment_count = db.query(Attachment).count()
    tag_count = db.query(Tag).count()
    last = db.query(Email).order_by(Email.archived_date.desc()).first()
    storage_bytes = _compute_storage_bytes()
    return {
        "total_emails": email_count,
        "total_attachments": attachment_count,
        "total_tags": tag_count,
        "storage_bytes": storage_bytes,
        "storage_human": _format_storage_bytes(storage_bytes),
        "last_sync": iso_utc(last.archived_date if last else None),
    }


@router.get("/tags")
def list_tags(db: Session = Depends(get_db)) -> dict:
    tags = db.query(Tag).order_by(Tag.name).all()
    return {
        "tags": [
            {"id": tag.id, "name": tag.name, "email_count": len(tag.emails)} for tag in tags
        ]
    }


@router.post("/tags")
def create_tag(payload: TagCreateRequest, db: Session = Depends(get_db)) -> dict:
    name = payload.name.strip()
    if not name:
        raise HTTPException(status_code=400, detail="Tag name cannot be empty")
    tag = db.query(Tag).filter(Tag.name == name).first()
    if not tag:
        tag = Tag(name=name)
        db.add(tag)
        db.flush()
    if payload.email_ids:
        emails = db.query(Email).filter(Email.id.in_(payload.email_ids)).all()
        for email in emails:
            if email not in tag.emails:
                tag.emails.append(email)
    db.commit()
    return {"id": tag.id, "name": tag.name, "email_ids": [email.id for email in tag.emails]}


class BackupVerifyRequest(BaseModel):
    backup_path: str


@router.post("/backup")
def create_backup() -> dict:
    """Create a Fernet-encrypted backup (tar.gz.enc). See app/backup.py for key handling."""
    backup_path = create_encrypted_backup()
    return {
        "status": "ok",
        "encrypted": True,
        "algorithm": "Fernet",
        "backup_path": str(backup_path),
        "file_name": backup_path.name,
    }


@router.post("/backup/verify")
def verify_backup_endpoint(payload: BackupVerifyRequest) -> dict:
    """Decrypt a backup and list its tar members, without restoring anything."""
    try:
        return verify_backup(Path(payload.backup_path))
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except FileNotFoundError as exc:
        raise HTTPException(status_code=404, detail="Backup file not found") from exc


@router.post("/backup/restore")
def restore_backup_endpoint(payload: BackupVerifyRequest) -> dict:
    """Verify and restore a backup after pausing scheduled synchronization."""
    try:
        verify_backup(Path(payload.backup_path))
        from .main import scheduler
        scheduler_was_running = scheduler.running
        if scheduler_was_running:
            scheduler.pause()
        try:
            return restore_encrypted_backup(Path(payload.backup_path))
        finally:
            if scheduler_was_running:
                scheduler.resume()
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except FileNotFoundError as exc:
        raise HTTPException(status_code=404, detail="Backup file not found") from exc
    except SQLAlchemyError as exc:
        raise HTTPException(status_code=500, detail="Database error during restore") from exc


class EmailDeleteRequest(BaseModel):
    confirm: str


@router.delete("/emails/{email_id}")
def delete_email(email_id: int, payload: EmailDeleteRequest, db: Session = Depends(get_db)) -> dict:
    if payload.confirm != "DELETE":
        raise HTTPException(status_code=400, detail="Confirmation text must be DELETE")
    email = db.get(Email, email_id)
    if not email or email.deleted_at is not None:
        raise HTTPException(status_code=404, detail="Email not found")

    email.deleted_at = datetime.utcnow()
    tombstone = db.query(DeletedEmail).filter(
        (DeletedEmail.gmail_uid == email.gmail_uid)
        | (DeletedEmail.gmail_message_id == email.gmail_message_id)
        | (DeletedEmail.hash == email.hash)
    ).first()
    if tombstone is None:
        db.add(DeletedEmail(gmail_uid=email.gmail_uid, gmail_message_id=email.gmail_message_id, hash=email.hash))
    db.commit()
    return {"status": "trash", "id": email_id, "gmail_deleted": False}


@router.get("/trash/emails")
def list_trash(db: Session = Depends(get_db)) -> dict:
    emails = db.query(Email).filter(Email.deleted_at.is_not(None)).order_by(Email.deleted_at.desc()).all()
    return {"emails": [_serialize_email_summary(email) for email in emails]}


@router.get("/emails/{email_id}")
def get_email(email_id: int, db: Session = Depends(get_db)) -> dict:
    email = db.get(Email, email_id)
    if not email or email.deleted_at is not None:
        raise HTTPException(status_code=404, detail="Email not found")
    return _serialize_email_detail(email)


@router.get("/attachments/{attachment_id}/details")
def get_attachment_details(attachment_id: int, db: Session = Depends(get_db)) -> dict:
    attachment = db.get(Attachment, attachment_id)
    if not attachment:
        raise HTTPException(status_code=404, detail="Attachment not found")
    return _serialize_attachment_summary(attachment)


@router.get("/attachments/{attachment_id}")
def download_attachment(attachment_id: int, db: Session = Depends(get_db)) -> FileResponse:
    attachment = db.get(Attachment, attachment_id)
    if not attachment:
        raise HTTPException(status_code=404, detail="Attachment not found")
    file_path = Path(attachment.file_path)
    safe_path = ensure_safe_path(file_path, [ARCHIVE_DIR])
    if not safe_path.exists():
        raise HTTPException(status_code=404, detail="Attachment file not found")
    return FileResponse(
        safe_path,
        media_type=attachment.mime_type,
        filename=attachment.filename,
        content_disposition_type="attachment",
    )


@router.get("/attachments/{attachment_id}/preview")
def preview_attachment(attachment_id: int, db: Session = Depends(get_db)) -> FileResponse:
    attachment = db.get(Attachment, attachment_id)
    if not attachment:
        raise HTTPException(status_code=404, detail="Attachment not found")
    file_path = Path(attachment.file_path)
    safe_path = ensure_safe_path(file_path, [ARCHIVE_DIR])
    if not safe_path.exists():
        raise HTTPException(status_code=404, detail="Attachment file not found")
    return FileResponse(safe_path, media_type=attachment.mime_type)


@router.get("/attachments/{attachment_id}/thumbnail")
def download_attachment_thumbnail(attachment_id: int, db: Session = Depends(get_db)) -> FileResponse:
    attachment = db.get(Attachment, attachment_id)
    if not attachment:
        raise HTTPException(status_code=404, detail="Attachment not found")
    if not attachment.thumbnail_path:
        raise HTTPException(status_code=404, detail="Thumbnail not found")
    thumbnail_path = Path(attachment.thumbnail_path)
    safe_path = ensure_safe_path(thumbnail_path, [ARCHIVE_DIR])
    if not safe_path.exists():
        raise HTTPException(status_code=404, detail="Thumbnail file not found")
    return FileResponse(safe_path, media_type="image/png", filename=safe_path.name)


@router.get("/search")
def search_archive(
    q: str = Query(..., min_length=1),
    search_type: str = Query("all", pattern="^(all|email|attachment)$"),
    page: int = Query(1, ge=1),
    per_page: int = Query(20, ge=1, le=MAX_PER_PAGE),
    date_from: datetime | None = Query(None),
    date_to: datetime | None = Query(None),
    tag: str | None = Query(None),
    mime_type: str | None = Query(None),
    has_attachments: bool | None = Query(None),
    db: Session = Depends(get_db),
) -> dict:
    response: dict[str, object] = {"query": q, "type": search_type}
    if search_type in {"all", "email"}:
        email_ids = _search_email_ids(db, q)
        if email_ids:
            email_query = db.query(Email).filter(Email.deleted_at.is_(None)).filter(Email.id.in_(email_ids))
            email_query = _apply_email_filters(
                email_query, date_from=date_from, date_to=date_to, tag=tag, mime_type=mime_type
            )
            if has_attachments is not None:
                if has_attachments:
                    email_query = email_query.filter(Email.attachments.any())
                else:
                    email_query = email_query.filter(~Email.attachments.any())
            emails = (
                email_query.order_by(Email.date_sent.desc())
                .offset((page - 1) * per_page)
                .limit(per_page)
                .all()
            )
        else:
            emails = []
        email_total = email_query.count() if email_ids else 0
        response["email_total"] = email_total
        response["emails"] = [_serialize_email_summary(email) for email in emails]
    if search_type in {"all", "attachment"}:
        attachment_ids = _search_attachment_ids(db, q)
        if attachment_ids:
            attachment_query = db.query(Attachment).join(Email, Attachment.email_id == Email.id).filter(
                Email.deleted_at.is_(None)
            )
            if mime_type:
                attachment_query = attachment_query.filter(
                    Attachment.mime_type.ilike(f"%{mime_type}%")
                )
            attachments = (
                attachment_query.order_by(Attachment.id.desc())
                .offset((page - 1) * per_page)
                .limit(per_page)
                .all()
            )
        else:
            attachments = []
        attachment_total = attachment_query.count() if attachment_ids else 0
        response["attachment_total"] = attachment_total
        response["attachments"] = [_serialize_attachment_summary(attachment) for attachment in attachments]
    return response


@router.get("/sync/status")
def get_sync_status(db: Session = Depends(get_db)) -> dict:
    email_count = db.query(Email).filter(Email.deleted_at.is_(None)).count()
    attachment_count = db.query(Attachment).count()
    highest_uid = _highest_uid_numeric(db)
    state = get_sync_state()
    # DB-derived last_sync is a fallback when the process has restarted
    # and in-memory state was reset.
    last = db.query(Email).order_by(Email.archived_date.desc()).first()
    last_sync = iso_utc(state.get("last_sync")) or iso_utc(last.archived_date if last else None)
    return {
        "status": state["status"],
        "started_at": iso_utc(state["started_at"]),
        "finished_at": iso_utc(state["finished_at"]),
        "processed": state["processed"],
        "synced": state["synced"],
        "failed": state["failed"],
        "last_error": state["last_error"],
        "last_sync": last_sync,
        # In-memory state and the DB should agree after a real sync;
        # take the max so a state-only test / a DB row deleted after
        # a sync does not hide the higher value.
        "highest_uid": max(int(state.get("highest_uid") or 0), highest_uid),
        "email_count": email_count,
        "attachment_count": attachment_count,
    }


@router.get("/stats")
def get_stats(db: Session = Depends(get_db)) -> dict:
    email_count = db.query(Email).filter(Email.deleted_at.is_(None)).count()
    attachment_count = db.query(Attachment).count()
    tag_count = db.query(Tag).count()
    last = db.query(Email).order_by(Email.archived_date.desc()).first()
    storage_bytes = _compute_storage_bytes()
    return {
        "total_emails": email_count,
        "total_attachments": attachment_count,
        "total_tags": tag_count,
        "storage_bytes": storage_bytes,
        "storage_human": _format_storage_bytes(storage_bytes),
        "last_sync": iso_utc(last.archived_date if last else None),
    }


@router.get("/tags")
def list_tags(db: Session = Depends(get_db)) -> dict:
    tags = db.query(Tag).order_by(Tag.name).all()
    return {
        "tags": [
            {"id": tag.id, "name": tag.name, "email_count": len(tag.emails)} for tag in tags
        ]
    }


@router.post("/tags")
def create_tag(payload: TagCreateRequest, db: Session = Depends(get_db)) -> dict:
    name = payload.name.strip()
    if not name:
        raise HTTPException(status_code=400, detail="Tag name cannot be empty")
    tag = db.query(Tag).filter(Tag.name == name).first()
    if not tag:
        tag = Tag(name=name)
        db.add(tag)
        db.flush()
    if payload.email_ids:
        emails = db.query(Email).filter(Email.id.in_(payload.email_ids)).all()
        for email in emails:
            if email not in tag.emails:
                tag.emails.append(email)
    db.commit()
    return {"id": tag.id, "name": tag.name, "email_ids": [email.id for email in tag.emails]}


class BackupVerifyRequest(BaseModel):
    backup_path: str


@router.post("/backup")
def create_backup() -> dict:
    """Create a Fernet-encrypted backup (tar.gz.enc). See app/backup.py for key handling."""
    backup_path = create_encrypted_backup()
    return {
        "status": "ok",
        "encrypted": True,
        "algorithm": "Fernet",
        "backup_path": str(backup_path),
        "file_name": backup_path.name,
    }


@router.post("/backup/verify")
def verify_backup_endpoint(payload: BackupVerifyRequest) -> dict:
    """Decrypt a backup and list its tar members, without restoring anything."""
    try:
        return verify_backup(Path(payload.backup_path))
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except FileNotFoundError as exc:
        raise HTTPException(status_code=404, detail="Backup file not found") from exc


@router.post("/backup/restore")
def restore_backup_endpoint(payload: BackupVerifyRequest) -> dict:
    """Verify and restore a backup after pausing scheduled synchronization."""
    try:
        verify_backup(Path(payload.backup_path))
        from .main import scheduler
        scheduler_was_running = scheduler.running
        if scheduler_was_running:
            scheduler.pause()
        try:
            return restore_encrypted_backup(Path(payload.backup_path))
        finally:
            if scheduler_was_running:
                scheduler.resume()
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except FileNotFoundError as exc:
        raise HTTPException(status_code=404, detail="Backup file not found") from exc
    except SQLAlchemyError as exc:
        raise HTTPException(status_code=500, detail="Database error during restore") from exc


class EmailDeleteRequest(BaseModel):
    confirm: str


@router.delete("/emails/{email_id}")
def delete_email(email_id: int, payload: EmailDeleteRequest, db: Session = Depends(get_db)) -> dict:
    if payload.confirm != "DELETE":
        raise HTTPException(status_code=400, detail="Confirmation text must be DELETE")
    email = db.get(Email, email_id)
    if not email or email.deleted_at is not None:
        raise HTTPException(status_code=404, detail="Email not found")

    email.deleted_at = datetime.utcnow()
    tombstone = db.query(DeletedEmail).filter(
        (DeletedEmail.gmail_uid == email.gmail_uid)
        | (DeletedEmail.gmail_message_id == email.gmail_message_id)
        | (DeletedEmail.hash == email.hash)
    ).first()
    if tombstone is None:
        db.add(DeletedEmail(gmail_uid=email.gmail_uid, gmail_message_id=email.gmail_message_id, hash=email.hash))
    db.commit()
    return {"status": "trash", "id": email_id, "gmail_deleted": False}


@router.get("/trash/emails")
def list_trash(db: Session = Depends(get_db)) -> dict:
    emails = db.query(Email).filter(Email.deleted_at.is_not(None)).order_by(Email.deleted_at.desc()).all()
    return {"emails": [_serialize_email_summary(email) for email in emails]}


@router.get("/emails/{email_id}")
def get_email(email_id: int, db: Session = Depends(get_db)) -> dict:
    email = db.get(Email, email_id)
    if not email or email.deleted_at is not None:
        raise HTTPException(status_code=404, detail="Email not found")
    return _serialize_email_detail(email)


@router.get("/attachments/{attachment_id}/details")
def get_attachment_details(attachment_id: int, db: Session = Depends(get_db)) -> dict:
    attachment = db.get(Attachment, attachment_id)
    if not attachment:
        raise HTTPException(status_code=404, detail="Attachment not found")
    return _serialize_attachment_summary(attachment)


@router.get("/attachments/{attachment_id}")
def download_attachment(attachment_id: int, db: Session = Depends(get_db)) -> FileResponse:
    attachment = db.get(Attachment, attachment_id)
    if not attachment:
        raise HTTPException(status_code=404, detail="Attachment not found")
    file_path = Path(attachment.file_path)
    safe_path = ensure_safe_path(file_path, [ARCHIVE_DIR])
    if not safe_path.exists():
        raise HTTPException(status_code=404, detail="Attachment file not found")
    return FileResponse(
        safe_path,
        media_type=attachment.mime_type,
        filename=attachment.filename,
        content_disposition_type="attachment",
    )


@router.get("/attachments/{attachment_id}/preview")
def preview_attachment(attachment_id: int, db: Session = Depends(get_db)) -> FileResponse:
    attachment = db.get(Attachment, attachment_id)
    if not attachment:
        raise HTTPException(status_code=404, detail="Attachment not found")
    file_path = Path(attachment.file_path)
    safe_path = ensure_safe_path(file_path, [ARCHIVE_DIR])
    if not safe_path.exists():
        raise HTTPException(status_code=404, detail="Attachment file not found")
    return FileResponse(safe_path, media_type=attachment.mime_type)


@router.get("/attachments/{attachment_id}/thumbnail")
def download_attachment_thumbnail(attachment_id: int, db: Session = Depends(get_db)) -> FileResponse:
    attachment = db.get(Attachment, attachment_id)
    if not attachment:
        raise HTTPException(status_code=404, detail="Attachment not found")
    if not attachment.thumbnail_path:
        raise HTTPException(status_code=404, detail="Thumbnail not found")
    thumbnail_path = Path(attachment.thumbnail_path)
    safe_path = ensure_safe_path(thumbnail_path, [ARCHIVE_DIR])
    if not safe_path.exists():
        raise HTTPException(status_code=404, detail="Thumbnail file not found")
    return FileResponse(safe_path, media_type="image/png", filename=safe_path.name)


@router.get("/search")
def search_archive(
    q: str = Query(..., min_length=1),
    search_type: str = Query("all", pattern="^(all|email|attachment)$"),
    page: int = Query(1, ge=1),
    per_page: int = Query(20, ge=1, le=MAX_PER_PAGE),
    date_from: datetime | None = Query(None),
    date_to: datetime | None = Query(None),
    tag: str | None = Query(None),
    mime_type: str | None = Query(None),
    has_attachments: bool | None = Query(None),
    db: Session = Depends(get_db),
) -> dict:
    response: dict[str, object] = {"query": q, "type": search_type}
    if search_type in {"all", "email"}:
        email_ids = _search_email_ids(db, q)
        if email_ids:
            email_query = db.query(Email).filter(Email.deleted_at.is_(None)).filter(Email.id.in_(email_ids))
            email_query = _apply_email_filters(
                email_query, date_from=date_from, date_to=date_to, tag=tag, mime_type=mime_type
            )
            if has_attachments is not None:
                if has_attachments:
                    email_query = email_query.filter(Email.attachments.any())
                else:
                    email_query = email_query.filter(~Email.attachments.any())
            emails = (
                email_query.order_by(Email.date_sent.desc())
                .offset((page - 1) * per_page)
                .limit(per_page)
                .all()
            )
        else:
            emails = []
        email_total = email_query.count() if email_ids else 0
        response["email_total"] = email_total
        response["emails"] = [_serialize_email_summary(email) for email in emails]
    if search_type in {"all", "attachment"}:
        attachment_ids = _search_attachment_ids(db, q)
        if attachment_ids:
            attachment_query = db.query(Attachment).join(Email, Attachment.email_id == Email.id).filter(
                Email.deleted_at.is_(None)
            )
            if mime_type:
                attachment_query = attachment_query.filter(
                    Attachment.mime_type.ilike(f"%{mime_type}%")
                )
            attachments = (
                attachment_query.order_by(Attachment.id.desc())
                .offset((page - 1) * per_page)
                .limit(per_page)
                .all()
            )
        else:
            attachments = []
        attachment_total = attachment_query.count() if attachment_ids else 0
        response["attachment_total"] = attachment_total
        response["attachments"] = [_serialize_attachment_summary(attachment) for attachment in attachments]
    return response


@router.get("/sync/status")
def get_sync_status(db: Session = Depends(get_db)) -> dict:
    email_count = db.query(Email).filter(Email.deleted_at.is_(None)).count()
    attachment_count = db.query(Attachment).count()
    highest_uid = _highest_uid_numeric(db)
    state = get_sync_state()
    # DB-derived last_sync is a fallback when the process has restarted
    # and in-memory state was reset.
    last = db.query(Email).order_by(Email.archived_date.desc()).first()
    last_sync = iso_utc(state.get("last_sync")) or iso_utc(last.archived_date if last else None)
    return {
        "status": state["status"],
        "started_at": iso_utc(state["started_at"]),
        "finished_at": iso_utc(state["finished_at"]),
        "processed": state["processed"],
        "synced": state["synced"],
        "failed": state["failed"],
        "last_error": state["last_error"],
        "last_sync": last_sync,
        # In-memory state and the DB should agree after a real sync;
        # take the max so a state-only test / a DB row deleted after
        # a sync does not hide the higher value.
        "highest_uid": max(int(state.get("highest_uid") or 0), highest_uid),
        "email_count": email_count,
        "attachment_count": attachment_count,
    }


@router.get("/stats")
def get_stats(db: Session = Depends(get_db)) -> dict:
    email_count = db.query(Email).filter(Email.deleted_at.is_(None)).count()
    attachment_count = db.query(Attachment).count()
    tag_count = db.query(Tag).count()
    last = db.query(Email).order_by(Email.archived_date.desc()).first()
    storage_bytes = _compute_storage_bytes()
    return {
        "total_emails": email_count,
        "total_attachments": attachment_count,
        "total_tags": tag_count,
        "storage_bytes": storage_bytes,
        "storage_human": _format_storage_bytes(storage_bytes),
        "last_sync": iso_utc(last.archived_date if last else None),
    }


@router.get("/tags")
def list_tags(db: Session = Depends(get_db)) -> dict:
    tags = db.query(Tag).order_by(Tag.name).all()
    return {
        "tags": [
            {"id": tag.id, "name": tag.name, "email_count": len(tag.emails)} for tag in tags
        ]
    }


@router.post("/tags")
def create_tag(payload: TagCreateRequest, db: Session = Depends(get_db)) -> dict:
    name = payload.name.strip()
    if not name:
        raise HTTPException(status_code=400, detail="Tag name cannot be empty")
    tag = db.query(Tag).filter(Tag.name == name).first()
    if not tag:
        tag = Tag(name=name)
        db.add(tag)
        db.flush()
    if payload.email_ids:
        emails = db.query(Email).filter(Email.id.in_(payload.email_ids)).all()
        for email in emails:
            if email not in tag.emails:
                tag.emails.append(email)
    db.commit()
    return {"id": tag.id, "name": tag.name, "email_ids": [email.id for email in tag.emails]}


class BackupVerifyRequest(BaseModel):
    backup_path: str


@router.post("/backup")
def create_backup() -> dict:
    """Create a Fernet-encrypted backup (tar.gz.enc). See app/backup.py for key handling."""
    backup_path = create_encrypted_backup()
    return {
        "status": "ok",
        "encrypted": True,
        "algorithm": "Fernet",
        "backup_path": str(backup_path),
        "file_name": backup_path.name,
    }


@router.post("/backup/verify")
def verify_backup_endpoint(payload: BackupVerifyRequest) -> dict:
    """Decrypt a backup and list its tar members, without restoring anything."""
    try:
        return verify_backup(Path(payload.backup_path))
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except FileNotFoundError as exc:
        raise HTTPException(status_code=404, detail="Backup file not found") from exc


@router.post("/backup/restore")
def restore_backup_endpoint(payload: BackupVerifyRequest) -> dict:
    """Verify and restore a backup after pausing scheduled synchronization."""
    try:
        verify_backup(Path(payload.backup_path))
        from .main import scheduler
        scheduler_was_running = scheduler.running
        if scheduler_was_running:
            scheduler.pause()
        try:
            return restore_encrypted_backup(Path(payload.backup_path))
        finally:
            if scheduler_was_running:
                scheduler.resume()
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except FileNotFoundError as exc:
        raise HTTPException(status_code=404, detail="Backup file not found") from exc
    except SQLAlchemyError as exc:
        raise HTTPException(status_code=500, detail="Database error during restore") from exc


class EmailDeleteRequest(BaseModel):
    confirm: str


@router.delete("/emails/{email_id}")
def delete_email(email_id: int, payload: EmailDeleteRequest, db: Session = Depends(get_db)) -> dict:
    if payload.confirm != "DELETE":
        raise HTTPException(status_code=400, detail="Confirmation text must be DELETE")
    email = db.get(Email, email_id)
    if not email or email.deleted_at is not None:
        raise HTTPException(status_code=404, detail="Email not found")

    email.deleted_at = datetime.utcnow()
    tombstone = db.query(DeletedEmail).filter(
        (DeletedEmail.gmail_uid == email.gmail_uid)
        | (DeletedEmail.gmail_message_id == email.gmail_message_id)
        | (DeletedEmail.hash == email.hash)
    ).first()
    if tombstone is None:
        db.add(DeletedEmail(gmail_uid=email.gmail_uid, gmail_message_id=email.gmail_message_id, hash=email.hash))
    db.commit()
    return {"status": "trash", "id": email_id, "gmail_deleted": False}


@router.get("/trash/emails")
def list_trash(db: Session = Depends(get_db)) -> dict:
    emails = db.query(Email).filter(Email.deleted_at.is_not(None)).order_by(Email.deleted_at.desc()).all()
    return {"emails": [_serialize_email_summary(email) for email in emails]}


@router.get("/emails/{email_id}")
def get_email(email_id: int, db: Session = Depends(get_db)) -> dict:
    email = db.get(Email, email_id)
    if not email or email.deleted_at is not None:
        raise HTTPException(status_code=404, detail="Email not found")
    return _serialize_email_detail(email)


@router.get("/attachments/{attachment_id}/details")
def get_attachment_details(attachment_id: int, db: Session = Depends(get_db)) -> dict:
    attachment = db.get(Attachment, attachment_id)
    if not attachment:
        raise HTTPException(status_code=404, detail="Attachment not found")
    return _serialize_attachment_summary(attachment)


@router.get("/attachments/{attachment_id}")
def download_attachment(attachment_id: int, db: Session = Depends(get_db)) -> FileResponse:
    attachment = db.get(Attachment, attachment_id)
    if not attachment:
        raise HTTPException(status_code=404, detail="Attachment not found")
    file_path = Path(attachment.file_path)
    safe_path = ensure_safe_path(file_path, [ARCHIVE_DIR])
    if not safe_path.exists():
        raise HTTPException(status_code=404, detail="Attachment file not found")
    return FileResponse(
        safe_path,
        media_type=attachment.mime_type,
        filename=attachment.filename,
        content_disposition_type="attachment",
    )


@router.get("/attachments/{attachment_id}/preview")
def preview_attachment(attachment_id: int, db: Session = Depends(get_db)) -> FileResponse:
    attachment = db.get(Attachment, attachment_id)
    if not attachment:
        raise HTTPException(status_code=404, detail="Attachment not found")
    file_path = Path(attachment.file_path)
    safe_path = ensure_safe_path(file_path, [ARCHIVE_DIR])
    if not safe_path.exists():
        raise HTTPException(status_code=404, detail="Attachment file not found")
    return FileResponse(safe_path, media_type=attachment.mime_type)


@router.get("/attachments/{attachment_id}/thumbnail")
def download_attachment_thumbnail(attachment_id: int, db: Session = Depends(get_db)) -> FileResponse:
    attachment = db.get(Attachment, attachment_id)
    if not attachment:
        raise HTTPException(status_code=404, detail="Attachment not found")
    if not attachment.thumbnail_path:
        raise HTTPException(status_code=404, detail="Thumbnail not found")
    thumbnail_path = Path(attachment.thumbnail_path)
    safe_path = ensure_safe_path(thumbnail_path, [ARCHIVE_DIR])
    if not safe_path.exists():
        raise HTTPException(status_code=404, detail="Thumbnail file not found")
    return FileResponse(safe_path, media_type="image/png", filename=safe_path.name)


@router.get("/search")
def search_archive(
    q: str = Query(..., min_length=1),
    search_type: str = Query("all", pattern="^(all|email|attachment)$"),
    page: int = Query(1, ge=1),
    per_page: int = Query(20, ge=1, le=MAX_PER_PAGE),
    date_from: datetime | None = Query(None),
    date_to: datetime | None = Query(None),
    tag: str | None = Query(None),
    mime_type: str | None = Query(None),
    has_attachments: bool | None = Query(None),
    db: Session = Depends(get_db),
) -> dict:
    response: dict[str, object] = {"query": q, "type": search_type}
    if search_type in {"all", "email"}:
        email_ids = _search_email_ids(db, q)
        if email_ids:
            email_query = db.query(Email).filter(Email.deleted_at.is_(None)).filter(Email.id.in_(email_ids))
            email_query = _apply_email_filters(
                email_query, date_from=date_from, date_to=date_to, tag=tag, mime_type=mime_type
            )
            if has_attachments is not None:
                if has_attachments:
                    email_query = email_query.filter(Email.attachments.any())
                else:
                    email_query = email_query.filter(~Email.attachments.any())
            emails = (
                email_query.order_by(Email.date_sent.desc())
                .offset((page - 1) * per_page)
                .limit(per_page)
                .all()
            )
        else:
            emails = []
        email_total = email_query.count() if email_ids else 0
        response["email_total"] = email_total
        response["emails"] = [_serialize_email_summary(email) for email in emails]
    if search_type in {"all", "attachment"}:
        attachment_ids = _search_attachment_ids(db, q)
        if attachment_ids:
            attachment_query = db.query(Attachment).join(Email, Attachment.email_id == Email.id).filter(
                Email.deleted_at.is_(None)
            )
            if mime_type:
                attachment_query = attachment_query.filter(
                    Attachment.mime_type.ilike(f"%{mime_type}%")
                )
            attachments = (
                attachment_query.order_by(Attachment.id.desc())
                .offset((page - 1) * per_page)
                .limit(per_page)
                .all()
            )
        else:
            attachments = []
        attachment_total = attachment_query.count() if attachment_ids else 0
        response["attachment_total"] = attachment_total
        response["attachments"] = [_serialize_attachment_summary(attachment) for attachment in attachments]
    return response


@router.get("/sync/status")
def get_sync_status(db: Session = Depends(get_db)) -> dict:
    email_count = db.query(Email).filter(Email.deleted_at.is_(None)).count()
    attachment_count = db.query(Attachment).count()
    highest_uid = _highest_uid_numeric(db)
    state = get_sync_state()
    # DB-derived last_sync is a fallback when the process has restarted
    # and in-memory state was reset.
    last = db.query(Email).order_by(Email.archived_date.desc()).first()
    last_sync = iso_utc(state.get("last_sync")) or iso_utc(last.archived_date if last else None)
    return {
        "status": state["status"],
        "started_at": iso_utc(state["started_at"]),
        "finished_at": iso_utc(state["finished_at"]),
        "processed": state["processed"],
        "synced": state["synced"],
        "failed": state["failed"],
        "last_error": state["last_error"],
        "last_sync": last_sync,
        # In-memory state and the DB should agree after a real sync;
        # take the max so a state-only test / a DB row deleted after
        # a sync does not hide the higher value.
        "highest_uid": max(int(state.get("highest_uid") or 0), highest_uid),
        "email_count": email_count,
        "attachment_count": attachment_count,
    }


@router.get("/stats")
def get_stats(db: Session = Depends(get_db)) -> dict:
    email_count = db.query(Email).filter(Email.deleted_at.is_(None)).count()
    attachment_count = db.query(Attachment).count()
    tag_count = db.query(Tag).count()
    last = db.query(Email).order_by(Email.archived_date.desc()).first()
    storage_bytes = _compute_storage_bytes()
    return {
        "total_emails": email_count,
        "total_attachments": attachment_count,
        "total_tags": tag_count,
        "storage_bytes": storage_bytes,
        "storage_human": _format_storage_bytes(storage_bytes),
        "last_sync": iso_utc(last.archived_date if last else None),
    }


@router.get("/tags")
def list_tags(db: Session = Depends(get_db)) -> dict:
    tags = db.query(Tag).order_by(Tag.name).all()
    return {
        "tags": [
            {"id": tag.id, "name": tag.name, "email_count": len(tag.emails)} for tag in tags
        ]
    }


@router.post("/tags")
def create_tag(payload: TagCreateRequest, db: Session = Depends(get_db)) -> dict:
    name = payload.name.strip()
    if not name:
        raise HTTPException(status_code=400, detail="Tag name cannot be empty")
    tag = db.query(Tag).filter(Tag.name == name).first()
    if not tag:
        tag = Tag(name=name)
        db.add(tag)
        db.flush()
    if payload.email_ids:
        emails = db.query(Email).filter(Email.id.in_(payload.email_ids)).all()
        for email in emails:
            if email not in tag.emails:
                tag.emails.append(email)
    db.commit()
    return {"id": tag.id, "name": tag.name, "email_ids": [email.id for email in tag.emails]}


class BackupVerifyRequest(BaseModel):
    backup_path: str


@router.post("/backup")
def create_backup() -> dict:
    """Create a Fernet-encrypted backup (tar.gz.enc). See app/backup.py for key handling."""
    backup_path = create_encrypted_backup()
    return {
        "status": "ok",
        "encrypted": True,
        "algorithm": "Fernet",
        "backup_path": str(backup_path),
        "file_name": backup_path.name,
    }


@router.post("/backup/verify")
def verify_backup_endpoint(payload: BackupVerifyRequest) -> dict:
    """Decrypt a backup and list its tar members, without restoring anything."""
    try:
        return verify_backup(Path(payload.backup_path))
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except FileNotFoundError as exc:
        raise HTTPException(status_code=404, detail="Backup file not found") from exc


@router.post("/backup/restore")
def restore_backup_endpoint(payload: BackupVerifyRequest) -> dict:
    """Verify and restore a backup after pausing scheduled synchronization."""
    try:
        verify_backup(Path(payload.backup_path))
        from .main import scheduler
        scheduler_was_running = scheduler.running
        if scheduler_was_running:
            scheduler.pause()
        try:
            return restore_encrypted_backup(Path(payload.backup_path))
        finally:
            if scheduler_was_running:
                scheduler.resume()
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except FileNotFoundError as exc:
        raise HTTPException(status_code=404, detail="Backup file not found") from exc
    except SQLAlchemyError as exc:
        raise HTTPException(status_code=500, detail="Database error during restore") from exc


class EmailDeleteRequest(BaseModel):
    confirm: str


@router.delete("/emails/{email_id}")
def delete_email(email_id: int, payload: EmailDeleteRequest, db: Session = Depends(get_db)) -> dict:
    if payload.confirm != "DELETE":
        raise HTTPException(status_code=400, detail="Confirmation text must be DELETE")
    email = db.get(Email, email_id)
    if not email or email.deleted_at is not None:
        raise HTTPException(status_code=404, detail="Email not found")

    email.deleted_at = datetime.utcnow()
    tombstone = db.query(DeletedEmail).filter(
        (DeletedEmail.gmail_uid == email.gmail_uid)
        | (DeletedEmail.gmail_message_id == email.gmail_message_id)
        | (DeletedEmail.hash == email.hash)
    ).first()
    if tombstone is None:
        db.add(DeletedEmail(gmail_uid=email.gmail_uid, gmail_message_id=email.gmail_message_id, hash=email.hash))
    db.commit()
    return {"status": "trash", "id": email_id, "gmail_deleted": False}


@router.get("/trash/emails")
def list_trash(db: Session = Depends(get_db)) -> dict:
    emails = db.query(Email).filter(Email.deleted_at.is_not(None)).order_by(Email.deleted_at.desc()).all()
    return {"emails": [_serialize_email_summary(email) for email in emails]}


@router.get("/emails/{email_id}")
def get_email(email_id: int, db: Session = Depends(get_db)) -> dict:
    email = db.get(Email, email_id)
    if not email or email.deleted_at is not None:
        raise HTTPException(status_code=404, detail="Email not found")
    return _serialize_email_detail(email)


@router.get("/attachments/{attachment_id}/details")
def get_attachment_details(attachment_id: int, db: Session = Depends(get_db)) -> dict:
    attachment = db.get(Attachment, attachment_id)
    if not attachment:
        raise HTTPException(status_code=404, detail="Attachment not found")
    return _serialize_attachment_summary(attachment)


@router.get("/attachments/{attachment_id}")
def download_attachment(attachment_id: int, db: Session = Depends(get_db)) -> FileResponse:
    attachment = db.get(Attachment, attachment_id)
    if not attachment:
        raise HTTPException(status_code=404, detail="Attachment not found")
    file_path = Path(attachment.file_path)
    safe_path = ensure_safe_path(file_path, [ARCHIVE_DIR])
    if not safe_path.exists():
        raise HTTPException(status_code=404, detail="Attachment file not found")
    return FileResponse(
        safe_path,
        media_type=attachment.mime_type,
        filename=attachment.filename,
        content_disposition_type="attachment",
    )


@router.get("/attachments/{attachment_id}/preview")
def preview_attachment(attachment_id: int, db: Session = Depends(get_db)) -> FileResponse:
    attachment = db.get(Attachment, attachment_id)
    if not attachment:
        raise HTTPException(status_code=404, detail="Attachment not found")
    file_path = Path(attachment.file_path)
    safe_path = ensure_safe_path(file_path, [ARCHIVE_DIR])
    if not safe_path.exists():
        raise HTTPException(status_code=404, detail="Attachment file not found")
    return FileResponse(safe_path, media_type=attachment.mime_type)


@router.get("/attachments/{attachment_id}/thumbnail")
def download_attachment_thumbnail(attachment_id: int, db: Session = Depends(get_db)) -> FileResponse:
    attachment = db.get(Attachment, attachment_id)
    if not attachment:
        raise HTTPException(status_code=404, detail="Attachment not found")
    if not attachment.thumbnail_path:
        raise HTTPException(status_code=404, detail="Thumbnail not found")
    thumbnail_path = Path(attachment.thumbnail_path)
    safe_path = ensure_safe_path(thumbnail_path, [ARCHIVE_DIR])
    if not safe_path.exists():
        raise HTTPException(status_code=404, detail="Thumbnail file not found")
    return FileResponse(safe_path, media_type="image/png", filename=safe_path.name)


@router.get("/search")
def search_archive(
    q: str = Query(..., min_length=1),
    search_type: str = Query("all", pattern="^(all|email|attachment)$"),
    page: int = Query(1, ge=1),
    per_page: int = Query(20, ge=1, le=MAX_PER_PAGE),
    date_from: datetime | None = Query(None),
    date_to: datetime | None = Query(None),
    tag: str | None = Query(None),
    mime_type: str | None = Query(None),
    has_attachments: bool | None = Query(None),
    db: Session = Depends(get_db),
) -> dict:
    response: dict[str, object] = {"query": q, "type": search_type}
    if search_type in {"all", "email"}:
        email_ids = _search_email_ids(db, q)
        if email_ids:
            email_query = db.query(Email).filter(Email.deleted_at.is_(None)).filter(Email.id.in_(email_ids))
            email_query = _apply_email_filters(
                email_query, date_from=date_from, date_to=date_to, tag=tag, mime_type=mime_type
            )
            if has_attachments is not None:
                if has_attachments:
                    email_query = email_query.filter(Email.attachments.any())
                else:
                    email_query = email_query.filter(~Email.attachments.any())
            emails = (
                email_query.order_by(Email.date_sent.desc())
                .offset((page - 1) * per_page)
                .limit(per_page)
                .all()
            )
        else:
            emails = []
        email_total = email_query.count() if email_ids else 0
        response["email_total"] = email_total
        response["emails"] = [_serialize_email_summary(email) for email in emails]
    if search_type in {"all", "attachment"}:
        attachment_ids = _search_attachment_ids(db, q)
        if attachment_ids:
            attachment_query = db.query(Attachment).join(Email, Attachment.email_id == Email.id).filter(
                Email.deleted_at.is_(None)
            )
            if mime_type:
                attachment_query = attachment_query.filter(
                    Attachment.mime_type.ilike(f"%{mime_type}%")
                )
            attachments = (
                attachment_query.order_by(Attachment.id.desc())
                .offset((page - 1) * per_page)
                .limit(per_page)
                .all()
            )
        else:
            attachments = []
        attachment_total = attachment_query.count() if attachment_ids else 0
        response["attachment_total"] = attachment_total
        response["attachments"] = [_serialize_attachment_summary(attachment) for attachment in attachments]
    return response


@router.get("/sync/status")
def get_sync_status(db: Session = Depends(get_db)) -> dict:
    email_count = db.query(Email).filter(Email.deleted_at.is_(None)).count()
    attachment_count = db.query(Attachment).count()
    highest_uid = _highest_uid_numeric(db)
    state = get_sync_state()
    # DB-derived last_sync is a fallback when the process has restarted
    # and in-memory state was reset.
    last = db.query(Email).order_by(Email.archived_date.desc()).first()
    last_sync = iso_utc(state.get("last_sync")) or iso_utc(last.archived_date if last else None)
    return {
        "status": state["status"],
        "started_at": iso_utc(state["started_at"]),
        "finished_at": iso_utc(state["finished_at"]),
        "processed": state["processed"],
        "synced": state["synced"],
        "failed": state["failed"],
        "last_error": state["last_error"],
        "last_sync": last_sync,
        # In-memory state and the DB should agree after a real sync;
        # take the max so a state-only test / a DB row deleted after
        # a sync does not hide the higher value.
        "highest_uid": max(int(state.get("highest_uid") or 0), highest_uid),
        "email_count": email_count,
        "attachment_count": attachment_count,
    }


@router.get("/stats")
def get_stats(db: Session = Depends(get_db)) -> dict:
    email_count = db.query(Email).filter(Email.deleted_at.is_(None)).count()
    attachment_count = db.query(Attachment).count()
    tag_count = db.query(Tag).count()
    last = db.query(Email).order_by(Email.archived_date.desc()).first()
    storage_bytes = _compute_storage_bytes()
    return {
        "total_emails": email_count,
        "total_attachments": attachment_count,
        "total_tags": tag_count,
        "storage_bytes": storage_bytes,
        "storage_human": _format_storage_bytes(storage_bytes),
        "last_sync": iso_utc(last.archived_date if last else None),
    }


@router.get("/tags")
def list_tags(db: Session = Depends(get_db)) -> dict:
    tags = db.query(Tag).order_by(Tag.name).all()
    return {
        "tags": [
            {"id": tag.id, "name": tag.name, "email_count": len(tag.emails)} for tag in tags
        ]
    }


@router.post("/tags")
def create_tag(payload: TagCreateRequest, db: Session = Depends(get_db)) -> dict:
    name = payload.name.strip()
    if not name:
        raise HTTPException(status_code=400, detail="Tag name cannot be empty")
    tag = db.query(Tag).filter(Tag.name == name).first()
    if not tag:
        tag = Tag(name=name)
        db.add(tag)
        db.flush()
    if payload.email_ids:
        emails = db.query(Email).filter(Email.id.in_(payload.email_ids)).all()
        for email in emails:
            if email not in tag.emails:
                tag.emails.append(email)
    db.commit()
    return {"id": tag.id, "name": tag.name, "email_ids": [email.id for email in tag.emails]}


class BackupVerifyRequest(BaseModel):
    backup_path: str


@router.post("/backup")
def create_backup() -> dict:
    """Create a Fernet-encrypted backup (tar.gz.enc). See app/backup.py for key handling."""
    backup_path = create_encrypted_backup()
    return {
        "status": "ok",
        "encrypted": True,
        "algorithm": "Fernet",
        "backup_path": str(backup_path),
        "file_name": backup_path.name,
    }


@router.post("/backup/verify")
def verify_backup_endpoint(payload: BackupVerifyRequest) -> dict:
    """Decrypt a backup and list its tar members, without restoring anything."""
    try:
        return verify_backup(Path(payload.backup_path))
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except FileNotFoundError as exc:
        raise HTTPException(status_code=404, detail="Backup file not found") from exc


@router.post("/backup/restore")
def restore_backup_endpoint(payload: BackupVerifyRequest) -> dict:
    """Verify and restore a backup after pausing scheduled synchronization."""
    try:
        verify_backup(Path(payload.backup_path))
        from .main import scheduler
        scheduler_was_running = scheduler.running
        if scheduler_was_running:
            scheduler.pause()
        try:
            return restore_encrypted_backup(Path(payload.backup_path))
        finally:
            if scheduler_was_running:
                scheduler.resume()
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except FileNotFoundError as exc:
        raise HTTPException(status_code=404, detail="Backup file not found") from exc
    except SQLAlchemyError as exc:
        raise HTTPException(status_code=500, detail="Database error during restore") from exc


class EmailDeleteRequest(BaseModel):
    confirm: str


@router.delete("/emails/{email_id}")
def delete_email(email_id: int, payload: EmailDeleteRequest, db: Session = Depends(get_db)) -> dict:
    if payload.confirm != "DELETE":
        raise HTTPException(status_code=400, detail="Confirmation text must be DELETE")
    email = db.get(Email, email_id)
    if not email or email.deleted_at is not None:
        raise HTTPException(status_code=404, detail="Email not found")

    email.deleted_at = datetime.utcnow()
    tombstone = db.query(DeletedEmail).filter(
        (DeletedEmail.gmail_uid == email.gmail_uid)
        | (DeletedEmail.gmail_message_id == email.gmail_message_id)
        | (DeletedEmail.hash == email.hash)
    ).first()
    if tombstone is None:
        db.add(DeletedEmail(gmail_uid=email.gmail_uid, gmail_message_id=email.gmail_message_id, hash=email.hash))
    db.commit()
    return {"status": "trash", "id": email_id, "gmail_deleted": False}


@router.get("/trash/emails")
def list_trash(db: Session = Depends(get_db)) -> dict:
    emails = db.query(Email).filter(Email.deleted_at.is_not(None)).order_by(Email.deleted_at.desc()).all()
    return {"emails": [_serialize_email_summary(email) for email in emails]}