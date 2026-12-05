from __future__ import annotations

import importlib
from datetime import datetime
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import text
from sqlalchemy.orm import Session


@pytest.fixture(autouse=True)
def setup_test_db(tmp_path: Path, monkeypatch):
    test_archive_dir = tmp_path / "archive"
    monkeypatch.setenv("ARCHIVE_DIR", str(test_archive_dir))
    monkeypatch.setenv(
        "DATABASE_URL",
        f"sqlite:///{test_archive_dir / 'database' / 'test_archive.db'}",
    )

    import app.config as config_module
    import app.database as db_module
    import app.models as models_module
    import app.storage as storage_module
    import app.clean_api as api_module
    import app.main as main_module
    import app.auth as auth_module

    importlib.reload(config_module)
    importlib.reload(auth_module)
    importlib.reload(storage_module)
    importlib.reload(db_module)
    importlib.reload(api_module)
    importlib.reload(main_module)
    importlib.reload(models_module)

    monkeypatch.setattr(config_module, "ARCHIVE_DIR", test_archive_dir, raising=False)
    monkeypatch.setattr(storage_module, "ARCHIVE_DIR", test_archive_dir, raising=False)
    monkeypatch.setattr(api_module, "ARCHIVE_DIR", test_archive_dir, raising=False)

    from app.database import init_db

    init_storage = importlib.import_module("app.storage")
    init_storage.init_archive_directories()
    init_db()

    yield


@pytest.fixture
def client():
    from app.main import app

    test_client = TestClient(app)
    test_client.post("/auth/login", json={"password": "pytest-family-password"})
    return test_client


def test_get_emails_empty(client: TestClient):
    response = client.get("/emails")
    assert response.status_code == 200
    assert response.json()["total"] == 0
    assert response.json()["emails"] == []


def test_create_tag_and_list_tags(client: TestClient):
    payload = {"name": "Taxes", "email_ids": []}
    response = client.post("/tags", json=payload)
    assert response.status_code == 200
    body = response.json()
    assert body["name"] == "Taxes"
    assert body["email_ids"] == []

    list_response = client.get("/tags")
    assert list_response.status_code == 200
    tags = list_response.json()["tags"]
    assert any(tag["name"] == "Taxes" for tag in tags)


def test_remove_tag_from_email_keeps_tag(client: TestClient):
    from app.database import engine

    from app.models import Email

    with Session(engine) as session:
        email = Email(
            gmail_uid="104",
            gmail_message_id="<message-104@example.com>",
            subject="Tagged email",
            sender="sender@example.com",
            recipients="recipient@example.com",
            forwarded_by="",
            date_sent=datetime.utcnow(),
            archived_date=datetime.utcnow(),
            folder="Inbox",
            body_text="Tagged email body.",
            body_html="<p>Tagged email body.</p>",
            eml_path="/archive/emails/2026/08/test.eml.gz",
            hash="dummyhash104",
        )
        session.add(email)
        session.commit()
        email_id = email.id

    create_response = client.post("/tags", json={"name": "Family", "email_ids": [email_id]})
    assert create_response.status_code == 200
    assert client.get(f"/emails/{email_id}").json()["tags"] == ["Family"]

    remove_response = client.delete(f"/emails/{email_id}/tags/Family")
    assert remove_response.status_code == 200
    assert remove_response.json()["status"] == "removed"
    assert remove_response.json()["tags"] == []
    assert client.get(f"/emails/{email_id}").json()["tags"] == []

    # The tag itself is kept, so it stays in GET /tags with count 0.
    tags = client.get("/tags").json()["tags"]
    assert any(tag["name"] == "Family" and tag["email_count"] == 0 for tag in tags)

    # Removing it again, and from a missing email, are both 404s.
    assert client.delete(f"/emails/{email_id}/tags/Family").status_code == 404
    assert client.delete("/emails/999999/tags/Family").status_code == 404


def test_get_email_by_id(client: TestClient, tmp_path: Path):
    from app.database import engine

    from app.models import Email

    with Session(engine) as session:
        email = Email(
            gmail_uid="103",
            gmail_message_id="<message-103@example.com>",
            subject="Email by ID",
            sender="sender@example.com",
            recipients="recipient@example.com",
            forwarded_by="",
            date_sent=datetime.utcnow(),
            archived_date=datetime.utcnow(),
            folder="Inbox",
            body_text="Email detail body.",
            body_html="<p>Email detail body.</p>",
            eml_path="/archive/emails/2026/08/test.eml.gz",
            hash="dummyhash103",
        )
        session.add(email)
        session.commit()
        email_id = email.id

    response = client.get(f"/emails/{email_id}")
    assert response.status_code == 200
    data = response.json()
    assert data["id"] == email_id
    assert data["subject"] == "Email by ID"


def test_search_returns_email_and_attachment(client: TestClient, tmp_path: Path):
    from app.database import engine
    from app.models import Email

    with Session(engine) as session:
        email = Email(
            gmail_uid="101",
            gmail_message_id="<message-101@example.com>",
            subject="Searchable email",
            sender="sender@example.com",
            recipients="recipient@example.com",
            forwarded_by="",
            date_sent=datetime.utcnow(),
            archived_date=datetime.utcnow(),
            folder="Inbox",
            body_text="This is a searchable archive email.",
            body_html="<p>This is a searchable archive email.</p>",
            eml_path="/archive/emails/2026/08/test.eml.gz",
            hash="dummyhash101",
        )
        session.add(email)
        session.commit()

    query_response = client.get("/search", params={"q": "searchable", "search_type": "email"})
    assert query_response.status_code == 200
    assert len(query_response.json().get("emails", [])) == 1

    attachment_response = client.get("/search", params={"q": "searchable", "search_type": "attachment"})
    assert attachment_response.status_code == 200
    assert attachment_response.json().get("attachments", []) == []


def test_search_without_query_filters_by_tag_and_date(client: TestClient, tmp_path: Path):
    from app.database import engine
    from app.models import Email, Tag

    with Session(engine) as session:
        tagged = Email(
            gmail_uid="105",
            gmail_message_id="<message-105@example.com>",
            subject="Tagged email",
            sender="sender@example.com",
            recipients="recipient@example.com",
            forwarded_by="",
            date_sent=datetime(2026, 11, 15),
            archived_date=datetime(2026, 11, 15),
            folder="Inbox",
            body_text="Tagged email body.",
            body_html="<p>Tagged email body.</p>",
            eml_path="/archive/emails/2026/11/test.eml.gz",
            hash="dummyhash105",
        )
        untagged = Email(
            gmail_uid="106",
            gmail_message_id="<message-106@example.com>",
            subject="Untagged email",
            sender="sender@example.com",
            recipients="recipient@example.com",
            forwarded_by="",
            date_sent=datetime(2026, 1, 10),
            archived_date=datetime(2026, 1, 10),
            folder="Inbox",
            body_text="Untagged email body.",
            body_html="<p>Untagged email body.</p>",
            eml_path="/archive/emails/2026/01/test.eml.gz",
            hash="dummyhash106",
        )
        session.add_all([tagged, untagged])
        session.flush()
        tag = Tag(name="Family")
        tag.emails.append(tagged)
        session.add(tag)
        session.commit()

    # No q at all is no longer a 422.
    response = client.get("/search")
    assert response.status_code == 200
    assert response.json()["email_total"] == 2

    # Tag filter only, no text.
    response = client.get("/search", params={"tag": "Family"})
    assert response.status_code == 200
    body = response.json()
    assert body["email_total"] == 1
    assert body["emails"][0]["subject"] == "Tagged email"

    # Date range only, no text.
    response = client.get("/search", params={"date_from": "2026-10-01T00:00:00", "date_to": "2026-12-01T00:00:00"})
    assert response.status_code == 200
    body = response.json()
    assert body["email_total"] == 1
    assert body["emails"][0]["subject"] == "Tagged email"


def test_stats_endpoint_reports_counts(client: TestClient, tmp_path: Path):
    from app.database import engine
    from app.models import Email, Attachment

    with Session(engine) as session:
        email = Email(
            gmail_uid="102",
            gmail_message_id="<message-102@example.com>",
            subject="Stats test",
            sender="sender@example.com",
            recipients="recipient@example.com",
            forwarded_by="",
            date_sent=datetime.utcnow(),
            archived_date=datetime.utcnow(),
            folder="Inbox",
            body_text="Stats email.",
            body_html="<p>Stats email.</p>",
            eml_path="/archive/emails/2026/08/test.eml.gz",
            hash="dummyhash102",
        )
        session.add(email)
        session.flush()
        attachment = Attachment(
            email_id=email.id,
            filename="hello.txt",
            extension="txt",
            mime_type="text/plain",
            size=20,
            sha256="attachmenthash102",
            file_path="/archive/attachments/txt/attachmenthash102.txt",
        )
        session.add(attachment)
        session.commit()

    response = client.get("/stats")
    assert response.status_code == 200
    body = response.json()
    assert body["total_emails"] == 1
    assert body["total_attachments"] == 1


def test_attachment_download_and_preview_serve_file(client: TestClient, tmp_path: Path):
    from app.database import engine
    from app.models import Email, Attachment

    file_path = tmp_path / "archive" / "attachments" / "txt" / "hello.txt"
    file_path.parent.mkdir(parents=True, exist_ok=True)
    file_path.write_bytes(b"hello attachment")

    with Session(engine) as session:
        email = Email(
            gmail_uid="104",
            gmail_message_id="<message-104@example.com>",
            subject="Download test",
            sender="sender@example.com",
            recipients="recipient@example.com",
            forwarded_by="",
            date_sent=datetime.utcnow(),
            archived_date=datetime.utcnow(),
            folder="Inbox",
            body_text="Download email.",
            body_html="<p>Download email.</p>",
            eml_path="/archive/emails/2026/08/test.eml.gz",
            hash="dummyhash104",
        )
        session.add(email)
        session.flush()
        attachment = Attachment(
            email_id=email.id,
            filename="hello.txt",
            extension="txt",
            mime_type="text/plain",
            size=16,
            sha256="attachmenthash104",
            file_path=str(file_path),
        )
        session.add(attachment)
        session.commit()
        attachment_id = attachment.id

    download = client.get(f"/attachments/{attachment_id}/download")
    assert download.status_code == 200
    assert download.content == b"hello attachment"
    assert "attachment" in download.headers.get("content-disposition", "")

    preview = client.get(f"/attachments/{attachment_id}/preview")
    assert preview.status_code == 200
    assert preview.content == b"hello attachment"


def test_backup_endpoint_creates_archive(client: TestClient, tmp_path: Path):
    response = client.post("/backup")
    assert response.status_code == 200
    data = response.json()
    assert data["status"] == "ok"
    assert data["encrypted"] is True
    assert data["backup_path"].endswith(".tar.gz.enc")
    backup_file = Path(data["backup_path"])
    assert backup_file.exists()
