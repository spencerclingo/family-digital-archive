from __future__ import annotations

import os
import re
from datetime import datetime
from pathlib import Path

from fastapi import APIRouter, Depends, HTTPException, Query
from fastapi.responses import FileResponse, JSONResponse
from pydantic import BaseModel
from sqlalchemy import text
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from .backup import create_encrypted_backup, list_backups, restore_encrypted_backup, verify_backup
from .config import ARCHIVE_DIR
from .database import SessionLocal
from .models import Attachment, DeletedEmail, Email, Tag
from .storage import ensure_safe_path
from .sync_state import get_sync_state
from .timeutil import iso_utc, to_utc_naive

router = APIRouter()


def get_db():
    with SessionLocal() as db:
        yield db


def serialize_attachment(item: Attachment) -> dict:
    return {"id": item.id, "filename": item.filename, "extension": item.extension, "mime_type": item.mime_type, "size": item.size, "sha256": item.sha256, "thumbnail_path": item.thumbnail_path, "extracted_text": item.extracted_text, "email_id": item.email_id, "download_url": f"/attachments/{item.id}"}


def serialize_email(item: Email) -> dict:
    return {"id": item.id, "gmail_uid": item.gmail_uid, "gmail_message_id": item.gmail_message_id, "subject": item.subject, "sender": item.sender, "recipients": item.recipients, "forwarded_by": item.forwarded_by, "date_sent": iso_utc(item.date_sent), "archived_date": iso_utc(item.archived_date), "folder": item.folder, "attachment_count": len(item.attachments), "tags": [tag.name for tag in item.tags]}


def serialize_email_detail(item: Email) -> dict:
    result = serialize_email(item)
    result.update({"body_text": item.body_text, "body_html": item.body_html, "eml_path": item.eml_path, "hash": item.hash, "attachments": [serialize_attachment(a) for a in item.attachments]})
    return result


def fts_query(query: str) -> str:
    return " ".join(re.findall(r"\w+", query, flags=re.UNICODE))


def search_email_ids(db: Session, query: str) -> list[int]:
    fts = fts_query(query)
    ids: set[int] = set()
    if fts:
        try:
            ids.update(row[0] for row in db.execute(text("SELECT rowid FROM email_fts WHERE email_fts MATCH :q"), {"q": fts}).fetchall())
        except SQLAlchemyError:
            db.rollback()
    try:
        for row in db.execute(text("SELECT DISTINCT e.id FROM emails e JOIN email_tag_association eta ON eta.email_id=e.id JOIN tags t ON t.id=eta.tag_id WHERE lower(t.name) LIKE lower(:q)"), {"q": f"%{query.strip()}%"}).fetchall():
            ids.add(row[0])
    except SQLAlchemyError:
        db.rollback()
    return list(ids)


def search_attachment_ids(db: Session, query: str) -> list[int]:
    fts = fts_query(query)
    if not fts:
        return []
    try:
        return [row[0] for row in db.execute(text("SELECT rowid FROM attachment_fts WHERE attachment_fts MATCH :q"), {"q": fts}).fetchall()]
    except SQLAlchemyError:
        db.rollback()
        return []


def apply_email_filters(query_builder, *, date_from=None, date_to=None, tag=None, mime_type=None):
    if date_from is not None:
        query_builder = query_builder.filter(Email.date_sent >= to_utc_naive(date_from))
    if date_to is not None:
        query_builder = query_builder.filter(Email.date_sent <= to_utc_naive(date_to))
    if tag:
        query_builder = query_builder.filter(Email.tags.any(Tag.name.ilike(f"%{tag}%")))
    if mime_type:
        query_builder = query_builder.filter(Email.attachments.any(Attachment.mime_type.ilike(f"%{mime_type}%")))
    return query_builder


@router.get("/emails")
def list_emails(page: int = Query(1, ge=1), per_page: int = Query(20, ge=1, le=100), query: str | None = Query(None, alias="query"), sender: str | None = None, recipient: str | None = None, folder: str | None = None, has_attachments: bool | None = None, date_from: datetime | None = None, date_to: datetime | None = None, tag: str | None = None, mime_type: str | None = None, db: Session = Depends(get_db)) -> dict:
    builder = db.query(Email).filter(Email.deleted_at.is_(None))
    if query:
        ids = search_email_ids(db, query)
        if not ids:
            return {"page": page, "per_page": per_page, "total": 0, "emails": []}
        builder = builder.filter(Email.id.in_(ids))
    if sender:
        builder = builder.filter(Email.sender.ilike(f"%{sender}%"))
    if recipient:
        builder = builder.filter(Email.recipients.ilike(f"%{recipient}%"))
    if folder:
        builder = builder.filter(Email.folder == folder)
    if has_attachments is not None:
        builder = builder.filter(Email.attachments.any()) if has_attachments else builder.filter(~Email.attachments.any())
    builder = apply_email_filters(builder, date_from=date_from, date_to=date_to, tag=tag, mime_type=mime_type)
    total = builder.count()
    items = builder.order_by(Email.date_sent.desc()).offset((page - 1) * per_page).limit(per_page).all()
    return {"page": page, "per_page": per_page, "total": total, "emails": [serialize_email(item) for item in items]}


@router.get("/emails/trash")
@router.get("/trash/emails")
def list_trash(db: Session = Depends(get_db)) -> dict:
    items = db.query(Email).filter(Email.deleted_at.is_not(None)).order_by(Email.deleted_at.desc()).all()
    return {"emails": [serialize_email(item) for item in items]}


@router.get("/emails/{email_id}/download")
def download_email(email_id: int, db: Session = Depends(get_db)):
    item = db.get(Email, email_id)
    if not item or item.deleted_at is not None:
        raise HTTPException(404, "Email not found")
    path = ensure_safe_path(Path(item.eml_path), [ARCHIVE_DIR])
    if not path.exists():
        raise HTTPException(404, "Email file not found")
    return FileResponse(path, media_type="application/gzip", filename=path.name)


@router.get("/emails/{email_id}")
def get_email(email_id: int, db: Session = Depends(get_db)) -> dict:
    item = db.get(Email, email_id)
    if not item or item.deleted_at is not None:
        raise HTTPException(404, "Email not found")
    return serialize_email_detail(item)


@router.get("/attachments/{attachment_id}/details")
def attachment_details(attachment_id: int, db: Session = Depends(get_db)) -> dict:
    item = db.get(Attachment, attachment_id)
    if not item or item.email.deleted_at is not None:
        raise HTTPException(404, "Attachment not found")
    return serialize_attachment(item)


@router.get("/attachments/{attachment_id}")
def download_attachment(attachment_id: int, db: Session = Depends(get_db)):
    item = db.get(Attachment, attachment_id)
    if not item or item.email.deleted_at is not None:
        raise HTTPException(404, "Attachment not found")
    path = ensure_safe_path(Path(item.file_path), [ARCHIVE_DIR])
    if not path.exists():
        raise HTTPException(404, "Attachment file not found")
    return FileResponse(path, media_type=item.mime_type, filename=item.filename)


@router.get("/attachments/{attachment_id}/download")
def download_attachment_by_path(attachment_id: int, db: Session = Depends(get_db)):
    # Same file as GET /attachments/{id}, but on its own path: the bare
    # /attachments/{id} URL is also the frontend attachment page, so the
    # proxy cannot tell a Download click from a page visit there.
    return download_attachment(attachment_id, db)


@router.get("/attachments/{attachment_id}/preview")
def preview_attachment(attachment_id: int, db: Session = Depends(get_db)):
    item = db.get(Attachment, attachment_id)
    if not item or item.email.deleted_at is not None:
        raise HTTPException(404, "Attachment not found")
    path = ensure_safe_path(Path(item.file_path), [ARCHIVE_DIR])
    if not path.exists():
        raise HTTPException(404, "Attachment file not found")
    return FileResponse(path, media_type=item.mime_type)


@router.get("/attachments/{attachment_id}/thumbnail")
def thumbnail_attachment(attachment_id: int, db: Session = Depends(get_db)):
    item = db.get(Attachment, attachment_id)
    if not item or item.email.deleted_at is not None:
        raise HTTPException(404, "Attachment not found")
    if not item.thumbnail_path:
        raise HTTPException(404, "Thumbnail not found")
    path = ensure_safe_path(Path(item.thumbnail_path), [ARCHIVE_DIR])
    if not path.exists():
        raise HTTPException(404, "Thumbnail not found")
    return FileResponse(path, media_type="image/png", filename=path.name)


@router.get("/search")
def search_archive(
    q: str = Query(""),
    search_type: str = Query("all", pattern="^(all|email|attachment)$"),
    page: int = Query(1, ge=1),
    per_page: int = Query(20, ge=1, le=100),
    date_from: datetime | None = Query(None),
    date_to: datetime | None = Query(None),
    tag: str | None = Query(None),
    mime_type: str | None = Query(None),
    has_attachments: bool | None = Query(None),
    db: Session = Depends(get_db),
) -> dict:
    result: dict[str, object] = {"query": q, "type": search_type}
    has_text = bool(q and q.strip())
    if search_type in {"all", "email"}:
        builder = db.query(Email).filter(Email.deleted_at.is_(None))
        if has_text:
            ids = search_email_ids(db, q)
            builder = builder.filter(Email.id.in_(ids)) if ids else None
        if builder is not None:
            builder = apply_email_filters(builder, date_from=date_from, date_to=date_to, tag=tag, mime_type=mime_type)
            if has_attachments is not None:
                builder = builder.filter(Email.attachments.any()) if has_attachments else builder.filter(~Email.attachments.any())
            emails = builder.order_by(Email.date_sent.desc()).offset((page - 1) * per_page).limit(per_page).all()
        else:
            emails = []
        result["email_total"] = builder.count() if builder is not None else 0
        result["emails"] = [serialize_email(item) for item in emails]
    if search_type in {"all", "attachment"}:
        builder = db.query(Attachment).join(Email).filter(Email.deleted_at.is_(None))
        if has_text:
            ids = search_attachment_ids(db, q)
            builder = builder.filter(Attachment.id.in_(ids)) if ids else None
        if builder is not None:
            # Filter attachments by their email's date/tags too, so the two
            # result lists agree when only filters (no text) are given.
            if date_from is not None:
                builder = builder.filter(Email.date_sent >= to_utc_naive(date_from))
            if date_to is not None:
                builder = builder.filter(Email.date_sent <= to_utc_naive(date_to))
            if tag:
                builder = builder.filter(Email.tags.any(Tag.name.ilike(f"%{tag}%")))
            if mime_type:
                builder = builder.filter(Attachment.mime_type.ilike(f"%{mime_type}%"))
            attachments = builder.order_by(Attachment.id.desc()).offset((page - 1) * per_page).limit(per_page).all()
        else:
            attachments = []
        result["attachment_total"] = builder.count() if builder is not None else 0
        result["attachments"] = [serialize_attachment(item) for item in attachments]
    return result


@router.get("/stats")
def stats(db: Session = Depends(get_db)) -> dict:
    total = 0
    for root, dirs, files in os.walk(ARCHIVE_DIR):
        dirs[:] = [d for d in dirs if d != "backups"]
        for name in files:
            total += (Path(root) / name).stat().st_size
    total_attachments = db.query(Attachment).join(Email).filter(Email.deleted_at.is_(None)).count()
    last = db.query(Email).filter(Email.deleted_at.is_(None)).order_by(Email.archived_date.desc()).first()
    return {"total_emails": db.query(Email).filter(Email.deleted_at.is_(None)).count(), "total_attachments": total_attachments, "total_tags": db.query(Tag).count(), "storage_bytes": total, "storage_human": f"{total / 1024 / 1024:.1f} MB", "last_sync": iso_utc(last.archived_date if last else None)}


@router.get("/tags")
def tags(db: Session = Depends(get_db)) -> dict:
    return {"tags": [{"id": tag.id, "name": tag.name, "email_count": len(tag.emails)} for tag in db.query(Tag).order_by(Tag.name).all()]}


class TagCreateRequest(BaseModel):
    name: str
    email_ids: list[int] | None = None


@router.post("/tags")
def create_tag(payload: TagCreateRequest, db: Session = Depends(get_db)) -> dict:
    name = payload.name.strip()
    if not name:
        raise HTTPException(400, "Tag name cannot be empty")
    tag = db.query(Tag).filter_by(name=name).first() or Tag(name=name)
    if tag.id is None:
        db.add(tag)
        db.flush()
    for email_id in payload.email_ids or []:
        email = db.get(Email, email_id)
        if email and email not in tag.emails:
            tag.emails.append(email)
    db.commit()
    return {"id": tag.id, "name": tag.name, "email_ids": [email.id for email in tag.emails]}


@router.delete("/emails/{email_id}/tags/{tag_name}")
def remove_tag_from_email(email_id: int, tag_name: str, db: Session = Depends(get_db)) -> dict:
    email = db.get(Email, email_id)
    if not email or email.deleted_at is not None:
        raise HTTPException(404, "Email not found")
    tag = db.query(Tag).filter_by(name=tag_name).first()
    if not tag or tag not in email.tags:
        raise HTTPException(404, "Tag not found on this email")
    email.tags.remove(tag)
    db.commit()
    # The tag itself is kept, so it stays available in GET /tags (with an
    # updated email_count) even when no email still carries it.
    return {"status": "removed", "id": email_id, "tag": tag.name, "tags": [t.name for t in email.tags]}


@router.get("/sync/status")
def sync_status(db: Session = Depends(get_db)) -> dict:
    state = get_sync_state()
    last = db.query(Email).filter(Email.deleted_at.is_(None)).order_by(Email.archived_date.desc()).first()
    highest = int(state.get("highest_uid") or 0)
    attachment_count = db.query(Attachment).join(Email).filter(Email.deleted_at.is_(None)).count()
    return {**state, "last_sync": state["last_sync"] or iso_utc(last.archived_date if last else None), "highest_uid": highest, "email_count": db.query(Email).filter(Email.deleted_at.is_(None)).count(), "attachment_count": attachment_count}


class BackupRequest(BaseModel):
    backup_path: str


@router.post("/backup")
def backup() -> dict:
    path = create_encrypted_backup()
    return {"status": "ok", "encrypted": True, "algorithm": "Fernet", "backup_path": str(path), "file_name": path.name}


@router.get("/backup")
def list_backup_files() -> dict:
    """List the encrypted backups available for restore (no key/snapshots)."""
    return {"backups": list_backups()}


@router.post("/backup/verify")
def backup_verify(payload: BackupRequest) -> dict:
    try:
        return verify_backup(Path(payload.backup_path))
    except (ValueError, FileNotFoundError) as exc:
        raise HTTPException(400, str(exc)) from exc


@router.post("/backup/restore")
def backup_restore(payload: BackupRequest) -> dict:
    try:
        verify_backup(Path(payload.backup_path))
        return restore_encrypted_backup(Path(payload.backup_path))
    except (ValueError, FileNotFoundError) as exc:
        raise HTTPException(400, str(exc)) from exc
    except Exception as exc:
        # The restore hot-reload failed and the DB was rolled back to the
        # pre-restore snapshot (see backup.py). The backend is still
        # serving the pre-restore DB, but a restart is the safe recovery
        # if anything is still inconsistent — say so explicitly.
        return JSONResponse(
            status_code=500,
            content={"detail": f"Restore failed: {exc}", "restart_required": True},
        )


class EmailDeleteRequest(BaseModel):
    confirm: str


@router.delete("/emails/{email_id}")
def delete_email(email_id: int, payload: EmailDeleteRequest, db: Session = Depends(get_db)) -> dict:
    if payload.confirm != "DELETE":
        raise HTTPException(400, "Confirmation text must be DELETE")
    email = db.get(Email, email_id)
    if not email or email.deleted_at is not None:
        raise HTTPException(404, "Email not found")
    email.deleted_at = datetime.utcnow()
    if not db.query(DeletedEmail).filter((DeletedEmail.gmail_uid == email.gmail_uid) | (DeletedEmail.gmail_message_id == email.gmail_message_id) | (DeletedEmail.hash == email.hash)).first():
        db.add(DeletedEmail(gmail_uid=email.gmail_uid, gmail_message_id=email.gmail_message_id, hash=email.hash))
    db.commit()
    return {"status": "trash", "id": email_id, "gmail_deleted": False}


@router.post("/emails/{email_id}/restore")
def restore_email(email_id: int, db: Session = Depends(get_db)) -> dict:
    email = db.get(Email, email_id)
    if not email or email.deleted_at is None:
        raise HTTPException(404, "Deleted email not found")
    email.deleted_at = None
    db.query(DeletedEmail).filter((DeletedEmail.gmail_uid == email.gmail_uid) | (DeletedEmail.gmail_message_id == email.gmail_message_id) | (DeletedEmail.hash == email.hash)).delete(synchronize_session=False)
    db.commit()
    return {"status": "restored", "id": email_id}


@router.delete("/emails/{email_id}/forever")
def forever_delete(email_id: int, payload: EmailDeleteRequest, db: Session = Depends(get_db)) -> dict:
    if payload.confirm != "DELETE FOREVER":
        raise HTTPException(400, "Confirmation text must be DELETE FOREVER")
    email = db.get(Email, email_id)
    if not email:
        raise HTTPException(404, "Email not found")

    tombstone = db.query(DeletedEmail).filter(
        (DeletedEmail.gmail_uid == email.gmail_uid)
        | (DeletedEmail.gmail_message_id == email.gmail_message_id)
        | (DeletedEmail.hash == email.hash)
    ).first()
    if tombstone is None:
        db.add(DeletedEmail(gmail_uid=email.gmail_uid, gmail_message_id=email.gmail_message_id, hash=email.hash))

    files = [Path(email.eml_path)] + [Path(p) for a in email.attachments for p in (a.file_path, a.thumbnail_path) if p]
    db.delete(email)
    db.commit()
    for path in files:
        try:
            safe = ensure_safe_path(path, [ARCHIVE_DIR])
            if safe.exists():
                safe.unlink()
        except (ValueError, OSError):
            pass
    return {"status": "deleted", "id": email_id, "gmail_deleted": False}
