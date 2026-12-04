from __future__ import annotations

import hashlib
import gzip
import imaplib
import logging
import os
from datetime import datetime
from email import message_from_bytes
from email import policy
from email.header import decode_header, make_header
from email.message import EmailMessage
from email.utils import parsedate_to_datetime
from pathlib import Path
from typing import Iterable

from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from .config import (
    ARCHIVE_DIR,
    GMAIL_EMAIL,
    GMAIL_APP_PASSWORD,
    GMAIL_IMAP_FOLDER,
    GMAIL_IMAP_HOST,
    GMAIL_IMAP_PORT,
)
from .database import SessionLocal
from .attachment_pipeline import extract_attachments_from_message, save_attachment_for_email
from importlib import import_module
from .models import Attachment, Email, DeletedEmail
from .storage import compute_sha256, ensure_safe_path, safe_write_bytes
from .timeutil import now_utc_naive, to_utc_naive

logger = logging.getLogger(__name__)
logger.setLevel(logging.INFO)


class ImapSyncError(Exception):
    pass


def _decode_header_value(value: bytes | str | None) -> str:
    if not value:
        return ""
    if isinstance(value, str):
        return value
    decoded_value = make_header(decode_header(value))
    return str(decoded_value)


def _extract_text_parts(message: EmailMessage) -> tuple[str, str]:
    body_text = ""
    body_html = ""
    for part in message.walk():
        content_type = part.get_content_type()
        disposition = part.get_content_disposition()
        if content_type == "text/plain" and disposition is None:
            body_text += part.get_content().strip() + "\n"
        elif content_type == "text/html" and disposition is None:
            body_html += part.get_content().strip() + "\n"
    return body_text.strip(), body_html.strip()


def _compute_eml_hash(eml_bytes: bytes) -> str:
    return hashlib.sha256(eml_bytes).hexdigest()


def _safe_archive_path(path: Path) -> Path:
    return ensure_safe_path(path, [ARCHIVE_DIR])


def _save_raw_eml(eml_bytes: bytes, date: datetime, filename: str) -> Path:
    year = f"{date.year:04d}"
    month = f"{date.month:02d}"
    target_dir = _safe_archive_path(ARCHIVE_DIR / "emails" / year / month)
    target_dir.mkdir(parents=True, exist_ok=True)
    target_path = target_dir / filename
    if target_path.exists():
        raise FileExistsError(f"Refusing to overwrite existing raw email file: {target_path}")
    # Compress the raw .eml bytes before writing to disk to save space and
    # ensure the archive stores immutable compressed files.
    compressed = gzip.compress(eml_bytes)
    return safe_write_bytes(target_path, compressed)


def _parse_email_message(raw_bytes: bytes) -> tuple[EmailMessage | object, str, str, str, str, datetime, str, str, str]:
    # Use the default policy to obtain an EmailMessage with helpers like get_body()
    try:
        message = message_from_bytes(raw_bytes, policy=policy.default)
    except Exception as exc:
        raise ImapSyncError(f"Unable to parse email message: {exc}")

    # Accept generic Message types; we'll handle body extraction robustly below

    subject = _decode_header_value(message.get("Subject"))
    sender = _decode_header_value(message.get("From"))
    recipients = _decode_header_value(message.get("To"))
    forwarded_by = _decode_header_value(message.get("From"))
    message_id = _decode_header_value(message.get("Message-ID"))

    date_sent = now_utc_naive()
    date_header = message.get("Date")
    if date_header:
        try:
            # parsedate_to_datetime keeps the header's offset, e.g.
            # 15:43 +0000 or 10:47 -0500. Normalise to naive UTC before
            # storing: the DB column is naive and the API serialises it
            # as UTC (with a Z suffix). Storing the wall-clock time
            # instead made UTC mail display 5h ahead in the browser.
            date_sent = to_utc_naive(parsedate_to_datetime(date_header))
        except Exception:
            # fallback to now (UTC)
            date_sent = now_utc_naive()

    # Prefer the EmailMessage helpers when available; otherwise walk parts
    try:
        body_text = ""
        body_html = ""
        if hasattr(message, "get_body"):
            plain = message.get_body(preferencelist=("plain",))
            html = message.get_body(preferencelist=("html",))
            if plain:
                body_text = plain.get_content().strip()
            if html:
                body_html = html.get_content().strip()
            if not plain and not html:
                body_text, body_html = _extract_text_parts(message)
        else:
            body_text, body_html = _extract_text_parts(message)
    except Exception:
        body_text, body_html = _extract_text_parts(message)

    return message, subject, sender, recipients, forwarded_by, date_sent, message_id, body_text, body_html


def _generate_eml_filename(date: datetime, uid: str) -> str:
    # Use gzipped .eml.gz filename extension
    return f"email-{date:%Y%m%d-%H%M%S}-{uid}.eml.gz"


def _connect_imap() -> imaplib.IMAP4_SSL:
    mailbox = imaplib.IMAP4_SSL(GMAIL_IMAP_HOST, GMAIL_IMAP_PORT)
    mailbox.login(GMAIL_EMAIL, GMAIL_APP_PASSWORD)
    return mailbox


def _fetch_highest_uid(session: Session) -> int:
    # gmail_uid is stored as String(255), so SQL string ordering is
    # lexicographic ("9" > "10"). Parse numerically in Python instead.
    # Resolve Email from app.models at call time (like DeletedEmail below
    # and SessionLocal in sync_imap): test fixtures reload the models
    # module per test, and the module-level import would go stale — its
    # mapper then fails to resolve the 'Tag' relationship.
    Email = import_module("app.models").Email
    highest = 0
    for (uid,) in session.query(Email.gmail_uid).all():
        try:
            value = int(uid)
        except (TypeError, ValueError):
            continue
        if value > highest:
            highest = value
    return highest


def sync_imap() -> dict[str, object]:
    # Resolve SessionLocal from the app.database module at call time so
    # test fixtures that reload the database module will be respected.
    # Same for the models: a restore hot-reload (or a fixture reload)
    # must not leave sync using a stale Email class.
    db_module = import_module("app.database")
    SessionLocal = getattr(db_module, "SessionLocal")
    Email = import_module("app.models").Email
    with SessionLocal() as session:
        highest_uid = _fetch_highest_uid(session)
        mailbox = _connect_imap()
        try:
            mailbox.select(GMAIL_IMAP_FOLDER)
            result, data = mailbox.uid("SEARCH", None, f"UID {highest_uid + 1}:*" )
            if result != "OK":
                raise ImapSyncError("Failed to search IMAP folder")

            uid_list = data[0].split() if data and data[0] else []
            synced = 0
            failed = 0
            errors: list[str] = []
            for uid_bytes in uid_list:
                uid = uid_bytes.decode("utf-8")
                from .models import DeletedEmail

                if session.query(DeletedEmail).filter_by(gmail_uid=uid).first():
                    continue

                # Per-message error handling: one bad email must not abort
                # the whole sync, and successful messages stay committed.
                try:
                    _, fetch_data = mailbox.uid("FETCH", uid, "(RFC822)")
                    if fetch_data is None or len(fetch_data) < 1:
                        continue
                    raw_bytes = fetch_data[0][1]
                    if not raw_bytes:
                        continue

                    email_hash = _compute_eml_hash(raw_bytes)
                    from .models import DeletedEmail

                    if session.query(DeletedEmail).filter_by(hash=email_hash).first():
                        continue
                    if session.query(Email).filter_by(hash=email_hash).first():
                        continue

                    email_message, subject, sender, recipients, forwarded_by, date_sent, message_id, body_text, body_html = _parse_email_message(raw_bytes)
                    eml_path = _save_raw_eml(raw_bytes, date_sent, _generate_eml_filename(date_sent, uid))

                    email_record = Email(
                        gmail_uid=uid,
                        gmail_message_id=message_id,
                        subject=subject,
                        sender=sender,
                        recipients=recipients,
                        forwarded_by=forwarded_by,
                        date_sent=date_sent,
                        archived_date=now_utc_naive(),
                        folder=GMAIL_IMAP_FOLDER,
                        body_text=body_text or "",
                        body_html=body_html or "",
                        eml_path=str(eml_path),
                        hash=email_hash,
                    )
                    session.add(email_record)
                    session.flush()

                    attachments = extract_attachments_from_message(email_message)
                    for filename, mime_type, data in attachments:
                        save_attachment_for_email(email_record, filename, mime_type, data, session)

                    session.commit()
                    synced += 1
                except IntegrityError:
                    session.rollback()
                    failed += 1
                    errors.append(f"UID {uid}: duplicate / integrity error")
                    logger.warning("Skipping UID %s: integrity error", uid)
                    continue
                except Exception as exc:  # noqa: BLE001 - per-message guard
                    session.rollback()
                    failed += 1
                    errors.append(f"UID {uid}: {exc}")
                    logger.warning("Skipping UID %s after error: %s", uid, exc)
                    continue

            # Post-sync highest UID, not the pre-sync value.
            post_highest_uid = _fetch_highest_uid(session)
            return {"synced": synced, "failed": failed, "errors": errors, "highest_uid": post_highest_uid}
        finally:
            mailbox.logout()
