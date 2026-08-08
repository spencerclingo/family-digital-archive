from __future__ import annotations

import importlib
import imaplib
from datetime import datetime
from email.message import EmailMessage
from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest

import app.storage as storage_module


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
            message["Subject"] = "Test Email"
            message["From"] = "sender@example.com"
            message["To"] = "recipient@example.com"
            message["Message-ID"] = "<message-1@example.com>"
            message.set_content("This is a test email body.")
            return "OK", [(b"1 (RFC822 {123}", message.as_bytes())]
        return "NO", []

    def logout(self):
        return "OK", [b"Logged out"]


@pytest.fixture(autouse=True)
def setup_test_db(tmp_path: Path, monkeypatch):
    test_archive_dir = tmp_path / "archive"
    monkeypatch.setenv("ARCHIVE_DIR", str(test_archive_dir))
    monkeypatch.setenv(
        "DATABASE_URL",
        f"sqlite:///{test_archive_dir / 'database' / 'test_archive.db'}",
    )

    from importlib import import_module, reload
    import app.config as config_module
    import app.database as db_module
    import app.models as models_module
    import app.storage as storage_module
    import app.attachment_pipeline as attachment_module
    import app.imap_sync as imap_module

    reload(config_module)
    reload(storage_module)
    reload(attachment_module)
    reload(imap_module)
    reload(db_module)
    reload(models_module)

    monkeypatch.setattr(config_module, "ARCHIVE_DIR", test_archive_dir, raising=False)
    monkeypatch.setattr(storage_module, "ARCHIVE_DIR", test_archive_dir, raising=False)
    monkeypatch.setattr(attachment_module, "ARCHIVE_DIR", test_archive_dir, raising=False)
    monkeypatch.setattr(imap_module, "ARCHIVE_DIR", test_archive_dir, raising=False)

    monkeypatch.setattr(config_module, "DATABASE_URL", f"sqlite:///{test_archive_dir / 'database' / 'test_archive.db'}", raising=False)

    from app.storage import init_archive_directories
    from app.database import init_db

    init_archive_directories()
    init_db()

    yield


def test_sync_imap_creates_email(monkeypatch):
    import importlib
    imap_module = importlib.reload(__import__("app.imap_sync", fromlist=["*"]))

    monkeypatch.setattr(imap_module, "_connect_imap", lambda: DummyIMAP())

    result = imap_module.sync_imap()

    assert result["synced"] == 1
    assert result["highest_uid"] == 0


def test_sync_imap_stores_attachment(monkeypatch, tmp_path: Path):
    import importlib
    imap_module = importlib.reload(__import__("app.imap_sync", fromlist=["*"]))

    class AttachmentIMAP(DummyIMAP):
        def uid(self, command, *args):
            if command == "SEARCH":
                return "OK", [b"1"]
            if command == "FETCH":
                message = EmailMessage()
                message["Subject"] = "Test Email With Attachment"
                message["From"] = "sender@example.com"
                message["To"] = "recipient@example.com"
                message["Message-ID"] = "<message-2@example.com>"
                message.set_content("This is a test email with an attachment.")
                message.add_attachment(
                    b"Hello attachment contents",
                    maintype="application",
                    subtype="octet-stream",
                    filename="hello.txt",
                )
                return "OK", [(b"1 (RFC822 {456}", message.as_bytes())]
            return "NO", []

    monkeypatch.setattr(imap_module, "_connect_imap", lambda: AttachmentIMAP())

    result = imap_module.sync_imap()

    assert result["synced"] == 1
    assert result["highest_uid"] == 0

    archive_root = tmp_path / "archive"
    attachment_dir = archive_root / "attachments" / "txt"
    assert any(attachment_dir.iterdir()), "Expected stored attachment in archive attachments directory"
