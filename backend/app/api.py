from __future__ import annotations

import os
import tarfile
from datetime import datetime
from pathlib import Path
from typing import Generator

from fastapi import APIRouter, Depends, HTTPException, Query
from fastapi.responses import FileResponse
from pydantic import BaseModel
from sqlalchemy import text
from sqlalchemy.orm import Session

from .config import ARCHIVE_DIR
from .database import SessionLocal
from .models import Attachment, Email, Tag
from .storage import ensure_safe_path

router = APIRouter()

MAX_PER_PAGE = 100


def get_db() -> Generator[Session, None, None]:
    with SessionLocal() as session:
        yield session


def _normalize_query(query: str) -> str:
    return query.replace('"', ' ').strip()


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
        "date_sent": email.date_sent.isoformat() if email.date_sent else None,
        "archived_date": email.archived_date.isoformat() if email.archived_date else None,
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
    email_ids: set[int] = set()
    if normalized:
        result = session.execute(
            text("SELECT rowid FROM email_fts WHERE email_fts MATCH :query"),
            {"query": normalized},
        )
        email_ids.update([row[0] for row in result.fetchall()])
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
    return list(email_ids)


def _search_attachment_ids(session: Session, query: str) -> list[int]:
    normalized = _normalize_query(query)
    attachment_ids: set[int] = set()
    if normalized:
        result = session.execute(
            text("SELECT rowid FROM attachment_fts WHERE attachment_fts MATCH :query"),
            {"query": normalized},
        )
        attachment_ids.update([row[0] for row in result.fetchall()])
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


def _create_backup_file() -> Path:
    backup_dir = ARCHIVE_DIR / "backups"
    backup_dir.mkdir(parents=True, exist_ok=True)
    timestamp = datetime.utcnow().strftime("%Y%m%d-%H%M%S")
    backup_path = backup_dir / f"backup-{timestamp}.tar.gz"
    with tarfile.open(backup_path, "w:gz") as tar:
        for root, _, files in os.walk(ARCHIVE_DIR):
            path_root = Path(root)
            relative_root = path_root.relative_to(ARCHIVE_DIR)
            if relative_root.parts and relative_root.parts[0] == "backups":
                continue
            for file_name in files:
                file_path = path_root / file_name
                archive_name = file_path.relative_to(ARCHIVE_DIR)
                tar.add(file_path, arcname=archive_name)
    return backup_path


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
    db: Session = Depends(get_db),
) -> dict:
    query_builder = db.query(Email)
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


@router.get("/emails/{email_id}")
def get_email(email_id: int, db: Session = Depends(get_db)) -> dict:
    email = db.get(Email, email_id)
    if not email:
        raise HTTPException(status_code=404, detail="Email not found")
    return _serialize_email_detail(email)


@router.get("/attachments/{attachment_id}")
def download_attachment(attachment_id: int, db: Session = Depends(get_db)) -> FileResponse:
    attachment = db.get(Attachment, attachment_id)
    if not attachment:
        raise HTTPException(status_code=404, detail="Attachment not found")
    file_path = Path(attachment.file_path)
    safe_path = ensure_safe_path(file_path, [ARCHIVE_DIR])
    if not safe_path.exists():
        raise HTTPException(status_code=404, detail="Attachment file not found")
    return FileResponse(safe_path, media_type=attachment.mime_type, filename=attachment.filename)


@router.get("/search")
def search_archive(
    q: str = Query(..., min_length=1),
    search_type: str = Query("all", pattern="^(all|email|attachment)$"),
    page: int = Query(1, ge=1),
    per_page: int = Query(20, ge=1, le=MAX_PER_PAGE),
    db: Session = Depends(get_db),
) -> dict:
    response: dict[str, object] = {"query": q, "type": search_type}
    if search_type in {"all", "email"}:
        email_ids = _search_email_ids(db, q)
        if email_ids:
            emails = (
                db.query(Email)
                .filter(Email.id.in_(email_ids))
                .order_by(Email.date_sent.desc())
                .offset((page - 1) * per_page)
                .limit(per_page)
                .all()
            )
        else:
            emails = []
        response["emails"] = [_serialize_email_summary(email) for email in emails]
    if search_type in {"all", "attachment"}:
        attachment_ids = _search_attachment_ids(db, q)
        if attachment_ids:
            attachments = (
                db.query(Attachment)
                .filter(Attachment.id.in_(attachment_ids))
                .order_by(Attachment.id.desc())
                .offset((page - 1) * per_page)
                .limit(per_page)
                .all()
            )
        else:
            attachments = []
        response["attachments"] = [_serialize_attachment_summary(attachment) for attachment in attachments]
    return response


@router.get("/sync/status")
def get_sync_status(db: Session = Depends(get_db)) -> dict:
    email_count = db.query(Email).count()
    attachment_count = db.query(Attachment).count()
    highest = db.query(Email).order_by(Email.gmail_uid.desc()).first()
    last_sync = highest.archived_date if highest else None
    return {
        "status": "idle",
        "last_sync": last_sync.isoformat() if last_sync else None,
        "highest_uid": int(highest.gmail_uid) if highest else 0,
        "email_count": email_count,
        "attachment_count": attachment_count,
    }


@router.get("/stats")
def get_stats(db: Session = Depends(get_db)) -> dict:
    email_count = db.query(Email).count()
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
        "last_sync": last.archived_date.isoformat() if last else None,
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


@router.post("/backup")
def create_backup() -> dict:
    backup_path = _create_backup_file()
    return {
        "status": "ok",
        "backup_path": str(backup_path),
        "file_name": backup_path.name,
    }
