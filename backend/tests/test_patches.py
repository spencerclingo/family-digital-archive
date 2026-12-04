"""Regression tests for the Phase 1-5 patches.

Covers: encrypted backup + verify/decrypt round-trip, real sync status,
numeric UID ordering (9 vs 10), PDF thumbnail failure guard,
per-message sync error handling, date/tag/MIME filters, and
GET /emails/{id}/download. Mocked IMAP only — no real Gmail.
"""
from __future__ import annotations

import gzip
import importlib
import tarfile
from datetime import datetime, timedelta
from email.message import EmailMessage
from pathlib import Path
from unittest.mock import patch

import pytest
from cryptography.fernet import Fernet
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session


@pytest.fixture(autouse=True)
def setup_test_db(tmp_path: Path, monkeypatch):
    test_archive_dir = tmp_path / "archive"
    monkeypatch.setenv("ARCHIVE_DIR", str(test_archive_dir))
    monkeypatch.setenv(
        "DATABASE_URL",
        f"sqlite:///{test_archive_dir / 'database' / 'test_archive.db'}",
    )
    monkeypatch.setenv("BACKUP_ENCRYPTION_KEY", Fernet.generate_key().decode())

    import app.config as config_module
    import app.database as db_module
    import app.models as models_module
    import app.storage as storage_module
    import app.api as api_module
    import app.main as main_module
    import app.backup as backup_module
    import app.sync_state as sync_state_module
    import app.imap_sync as imap_module
    import app.attachment_pipeline as attachment_module

    importlib.reload(config_module)
    importlib.reload(storage_module)
    importlib.reload(db_module)
    importlib.reload(api_module)
    importlib.reload(main_module)
    importlib.reload(backup_module)
    importlib.reload(imap_module)
    importlib.reload(attachment_module)
    importlib.reload(models_module)

    monkeypatch.setattr(config_module, "ARCHIVE_DIR", test_archive_dir, raising=False)
    monkeypatch.setattr(storage_module, "ARCHIVE_DIR", test_archive_dir, raising=False)
    monkeypatch.setattr(api_module, "ARCHIVE_DIR", test_archive_dir, raising=False)
    monkeypatch.setattr(backup_module, "ARCHIVE_DIR", test_archive_dir, raising=False)
    monkeypatch.setattr(imap_module, "ARCHIVE_DIR", test_archive_dir, raising=False)
    monkeypatch.setattr(attachment_module, "ARCHIVE_DIR", test_archive_dir, raising=False)

    from app.database import init_db

    init_storage = importlib.import_module("app.storage")
    init_storage.init_archive_directories()
    init_db()

    # Reset in-memory sync state between tests.
    sync_state_module._state.update(
        {
            "status": "idle",
            "started_at": None,
            "finished_at": None,
            "processed": 0,
            "synced": 0,
            "failed": 0,
            "highest_uid": 0,
            "last_error": None,
            "last_sync": None,
        }
    )
    yield


@pytest.fixture
def client():
    from app.main import app

    return TestClient(app, raise_server_exceptions=False)


def _insert_email(email_id_uid="100", subject="Test", date=None, **kwargs):
    from app.database import engine
    from app.models import Email

    date = date or datetime(2026, 1, 15, 12, 0, 0)
    with Session(engine) as session:
        email = Email(
            gmail_uid=email_id_uid,
            gmail_message_id=f"<message-{email_id_uid}@example.com>",
            subject=subject,
            sender=kwargs.get("sender", "sender@example.com"),
            recipients="recipient@example.com",
            forwarded_by="",
            date_sent=date,
            archived_date=datetime.utcnow(),
            folder="Inbox",
            body_text=kwargs.get("body_text", "Test body."),
            body_html="<p>Test body.</p>",
            eml_path="/archive/emails/2026/01/test.eml.gz",
            hash=f"hash-{email_id_uid}-{'x' * 40}",
        )
        session.add(email)
        session.commit()
        return email.id


# 1. Encrypted backup
def test_backup_is_encrypted_and_verifies(client: TestClient):
    response = client.post("/backup")
    assert response.status_code == 200
    data = response.json()
    assert data["encrypted"] is True
    assert data["backup_path"].endswith(".tar.gz.enc")
    backup_file = Path(data["backup_path"])
    assert backup_file.exists()
    # The file must not be a readable plain tar.gz.
    with pytest.raises(tarfile.ReadError):
        with tarfile.open(backup_file, "r:gz") as tar:
            tar.getnames()

    verify = client.post("/backup/verify", json={"backup_path": str(backup_file)})
    assert verify.status_code == 200
    assert verify.json()["encrypted"] is True
    assert any("database" in m for m in verify.json()["members"])


def test_backup_decrypt_roundtrip(client: TestClient, tmp_path: Path):
    from app.backup import decrypt_backup_file

    response = client.post("/backup")
    enc_path = Path(response.json()["backup_path"])
    dest = tmp_path / "restored.tar.gz"
    out = decrypt_backup_file(enc_path, dest)
    assert out.exists()
    with tarfile.open(out, "r:gz") as tar:
        members = tar.getnames()
    assert any("database" in m for m in members)


# 2. Real sync status
def test_sync_status_reports_real_state(client: TestClient):
    import app.sync_state as sync_state

    sync_state.set_running()
    response = client.get("/sync/status")
    assert response.status_code == 200
    assert response.json()["status"] == "running"

    sync_state.set_finished(synced=3, failed=1, highest_uid=42)
    response = client.get("/sync/status")
    body = response.json()
    assert body["status"] == "idle"
    assert body["synced"] == 3
    assert body["failed"] == 1
    assert body["highest_uid"] == 42


def test_post_sync_returns_202_and_updates_status(client: TestClient, monkeypatch):
    import app.imap_sync as imap_module

    class DummyIMAP:
        def login(self, user, password):
            return "OK", [b"Logged in"]

        def select(self, folder):
            return "OK", [b"1"]

        def uid(self, command, *args):
            if command == "SEARCH":
                return "OK", [b"1"]
            if command == "FETCH":
                message = EmailMessage()
                message["Subject"] = "Sync status test"
                message["From"] = "sender@example.com"
                message["To"] = "recipient@example.com"
                message["Message-ID"] = "<sync-status@example.com>"
                message.set_content("Hello sync.")
                return "OK", [(b"1 (RFC822 {123}", message.as_bytes())]
            return "NO", []

        def logout(self):
            return "OK", [b"Logged out"]

    monkeypatch.setattr(imap_module, "_connect_imap", lambda: DummyIMAP())
    response = client.post("/sync")
    assert response.status_code == 202
    assert response.json()["status"] in {"started", "already_running"}

    status = client.get("/sync/status")
    body = status.json()
    assert body["status"] == "idle"
    assert body["synced"] == 1
    assert body["highest_uid"] == 1


# 3. Numeric UID ordering
def test_fetch_highest_uid_numeric_9_vs_10():
    from app.database import engine
    from app.imap_sync import _fetch_highest_uid
    from app.models import Email

    with Session(engine) as session:
        for uid in ("9", "10"):
            session.add(
                Email(
                    gmail_uid=uid,
                    gmail_message_id=f"<uid-{uid}@example.com>",
                    subject=f"UID {uid}",
                    sender="s@example.com",
                    recipients="r@example.com",
                    forwarded_by="",
                    date_sent=datetime.utcnow(),
                    archived_date=datetime.utcnow(),
                    folder="Inbox",
                    body_text="x",
                    body_html="<p>x</p>",
                    eml_path=f"/archive/emails/2026/01/{uid}.eml.gz",
                    hash=f"hash-uid-{uid}-{'y' * 40}",
                )
            )
        session.commit()
        assert _fetch_highest_uid(session) == 10


# 4. PDF thumbnail failure guard
def test_pdf_thumbnail_failure_does_not_abort():
    from app.database import engine
    from app.attachment_pipeline import save_attachment_for_email
    from app.models import Email

    with Session(engine) as session:
        email = Email(
            gmail_uid="200",
            gmail_message_id="<pdf@example.com>",
            subject="PDF test",
            sender="s@example.com",
            recipients="r@example.com",
            forwarded_by="",
            date_sent=datetime.utcnow(),
            archived_date=datetime.utcnow(),
            folder="Inbox",
            body_text="pdf",
            body_html="<p>pdf</p>",
            eml_path="/archive/emails/2026/01/200.eml.gz",
            hash="hash-pdf-200" + "z" * 40,
        )
        session.add(email)
        session.flush()
        # Not a real PDF — thumbnail generation must fail gracefully.
        record = save_attachment_for_email(
            email, "broken.pdf", "application/pdf", b"%PDF- not a real pdf", session
        )
        assert record.thumbnail_path is None
        assert record.filename == "broken.pdf"


# 5. Per-message error handling
def test_sync_continues_after_bad_email(monkeypatch):
    import app.imap_sync as imap_module

    class TwoMessageIMAP:
        def login(self, user, password):
            return "OK", [b"Logged in"]

        def select(self, folder):
            return "OK", [b"2"]

        def uid(self, command, *args):
            if command == "SEARCH":
                return "OK", [b"1 2"]
            if command == "FETCH":
                uid = args[0] if args else "1"
                message = EmailMessage()
                message["Subject"] = "Good" if uid == "1" else "Bad"
                message["From"] = "sender@example.com"
                message["To"] = "recipient@example.com"
                message["Message-ID"] = (
                    "<good@example.com>" if uid == "1" else "<bad@example.com>"
                )
                message.set_content("Body.")
                return "OK", [(b"1 (RFC822 {123}", message.as_bytes())]
            return "NO", []

        def logout(self):
            return "OK", [b"Logged out"]

    monkeypatch.setattr(imap_module, "_connect_imap", lambda: TwoMessageIMAP())
    original_parse = imap_module._parse_email_message

    def flaky_parse(raw_bytes):
        if b"bad@example.com" in raw_bytes:
            raise imap_module.ImapSyncError("simulated parse failure")
        return original_parse(raw_bytes)

    monkeypatch.setattr(imap_module, "_parse_email_message", flaky_parse)
    result = imap_module.sync_imap()
    assert result["synced"] == 1
    assert result["failed"] == 1
    assert result["highest_uid"] == 1


# 6. Filters
def test_emails_date_tag_mime_filters(client: TestClient):
    from app.database import engine
    from app.models import Attachment, Email, Tag

    old_id = _insert_email("300", "Old", date=datetime(2025, 1, 1))
    new_id = _insert_email("301", "New", date=datetime(2026, 6, 1))

    with Session(engine) as session:
        tag = Tag(name="Taxes")
        session.add(tag)
        email = session.get(Email, new_id)
        email.tags.append(tag)
        attachment = Attachment(
            email_id=new_id,
            filename="doc.pdf",
            extension="pdf",
            mime_type="application/pdf",
            size=10,
            sha256="mimehash301" + "a" * 40,
            file_path="/archive/attachments/pdf/mimehash301.pdf",
        )
        session.add(attachment)
        session.commit()

    resp = client.get("/emails", params={"date_from": "2026-01-01T00:00:00"})
    assert resp.status_code == 200
    assert [e["id"] for e in resp.json()["emails"]] == [new_id]

    resp = client.get("/emails", params={"tag": "Taxes"})
    assert [e["id"] for e in resp.json()["emails"]] == [new_id]

    resp = client.get("/emails", params={"mime_type": "application/pdf"})
    assert [e["id"] for e in resp.json()["emails"]] == [new_id]

    resp = client.get("/search", params={"q": "New", "tag": "Taxes"})
    assert resp.status_code == 200
    assert len(resp.json().get("emails", [])) == 1


# 7. Download .eml.gz
def test_download_eml_gz(client: TestClient, tmp_path: Path):
    from app.database import engine
    from app.models import Email
    import app.config as config_module

    archive_dir = Path(config_module.ARCHIVE_DIR)
    eml_dir = archive_dir / "emails" / "2026" / "01"
    eml_dir.mkdir(parents=True, exist_ok=True)
    eml_path = eml_dir / "test-download.eml.gz"
    eml_path.write_bytes(gzip.compress(b"Subject: Hi\n\nHello"))

    with Session(engine) as session:
        email = Email(
            gmail_uid="400",
            gmail_message_id="<download@example.com>",
            subject="Download",
            sender="s@example.com",
            recipients="r@example.com",
            forwarded_by="",
            date_sent=datetime.utcnow(),
            archived_date=datetime.utcnow(),
            folder="Inbox",
            body_text="Hi",
            body_html="<p>Hi</p>",
            eml_path=str(eml_path),
            hash="hash-download-400" + "q" * 40,
        )
        session.add(email)
        session.commit()
        email_id = email.id

    resp = client.get(f"/emails/{email_id}/download")
    assert resp.status_code == 200
    assert gzip.decompress(resp.content) == b"Subject: Hi\n\nHello"


# 8. FTS5 search: hyphenated / special-character queries must not 500
def test_search_hyphenated_query_returns_200_and_finds_email(client: TestClient):
    email_id = _insert_email(
        "500",
        "Archive sync test",
        body_text=(
            "This is a test email to verify the archive sync still works. "
            "Test phrase to search for after syncing: archive-sync-test-2026-12-04"
        ),
    )

    # The exact queries that returned 500 before the fix (FTS5 treats '-'
    # as query syntax, so the raw query raised "no such column: test").
    for query in ("archive-test", "archive-sync-test-2026-12-04"):
        resp = client.get("/search", params={"q": query})
        assert resp.status_code == 200, query
        found = [e["id"] for e in resp.json().get("emails", [])]
        assert email_id in found, query

    # Plain single-term search still works.
    resp = client.get("/search", params={"q": "archive"})
    assert resp.status_code == 200
    assert email_id in [e["id"] for e in resp.json().get("emails", [])]


def test_search_special_characters_do_not_500(client: TestClient):
    _insert_email(
        "501",
        "Archive sync test",
        body_text="archive-sync-test-2026-12-04",
    )
    for query in (
        "archive*test",
        "archive (test)",
        '"archive-test"',
        "archive:test",
        "archive^test",
        "---",
        "!!!",
    ):
        resp = client.get("/search", params={"q": query})
        assert resp.status_code == 200, query


def test_emails_q_hyphenated_query_returns_200(client: TestClient):
    email_id = _insert_email(
        "502",
        "Archive sync test",
        body_text="archive-sync-test-2026-12-04",
    )
    resp = client.get("/emails", params={"query": "archive-test"})
    assert resp.status_code == 200
    assert email_id in [e["id"] for e in resp.json().get("emails", [])]


def test_search_attachment_hyphenated_query_returns_200(client: TestClient):
    from app.database import engine
    from app.models import Attachment

    email_id = _insert_email("503", "Attachment test", body_text="See attachment.")
    with Session(engine) as session:
        attachment = Attachment(
            email_id=email_id,
            filename="archive-sync-test-2026-12-04.txt",
            extension="txt",
            mime_type="text/plain",
            size=10,
            sha256="attachhyphen503" + "b" * 40,
            file_path="/archive/attachments/txt/attachhyphen503.txt",
            extracted_text="archive-sync-test-2026-12-04",
        )
        session.add(attachment)
        session.commit()
        attachment_id = attachment.id

    resp = client.get(
        "/search", params={"q": "archive-test", "search_type": "attachment"}
    )
    assert resp.status_code == 200
    assert attachment_id in [a["id"] for a in resp.json().get("attachments", [])]

    resp = client.get(
        "/search",
        params={"q": "archive-sync-test-2026-12-04", "search_type": "attachment"},
    )
    assert resp.status_code == 200
    assert attachment_id in [a["id"] for a in resp.json().get("attachments", [])]
