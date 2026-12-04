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
    import app.clean_api as api_module
    import app.main as main_module
    import app.backup as backup_module
    import app.sync_state as sync_state_module
    import app.imap_sync as imap_module
    import app.attachment_pipeline as attachment_module
    import app.auth as auth_module

    importlib.reload(config_module)
    importlib.reload(storage_module)
    importlib.reload(db_module)
    importlib.reload(api_module)
    importlib.reload(main_module)
    importlib.reload(backup_module)
    importlib.reload(imap_module)
    importlib.reload(attachment_module)
    importlib.reload(models_module)
    importlib.reload(auth_module)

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

    test_client = TestClient(app, raise_server_exceptions=False)
    test_client.post("/auth/login", json={"password": "pytest-family-password"})
    return test_client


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


# 9. Timezone: datetimes are stored naive UTC and serialised with a Z suffix
# (regression for the bug where a Google mail dated 15:43 +0000 displayed
# as 15:43 local time — 5h ahead in EST, in the future — because the
# offset was stripped on ingest and isoformat() had no timezone marker).
def _raw_email(date_header: str | None, subject: str = "TZ test") -> bytes:
    message = EmailMessage()
    message["Subject"] = subject
    message["From"] = "sender@example.com"
    message["To"] = "recipient@example.com"
    message["Message-ID"] = "<tz@example.com>"
    if date_header is not None:
        message["Date"] = date_header
    message.set_content("Timezone test body.")
    return message.as_bytes()


def test_parse_utc_header_is_stored_as_utc_naive():
    from app.imap_sync import _parse_email_message

    _, _, _, _, _, date_sent, _, _, _ = _parse_email_message(
        _raw_email("Fri, 4 Dec 2026 15:43:00 +0000")
    )
    assert date_sent.tzinfo is None
    assert date_sent == datetime(2026, 12, 4, 15, 43, 0)


def test_parse_minus0500_header_converts_to_utc():
    from app.imap_sync import _parse_email_message

    _, _, _, _, _, date_sent, _, _, _ = _parse_email_message(
        _raw_email("Fri, 4 Dec 2026 10:47:26 -0500")
    )
    assert date_sent.tzinfo is None
    assert date_sent == datetime(2026, 12, 4, 15, 47, 26)


def test_parse_naive_header_is_treated_as_utc():
    from app.imap_sync import _parse_email_message

    _, _, _, _, _, date_sent, _, _, _ = _parse_email_message(
        _raw_email("Fri, 4 Dec 2026 15:43:00")
    )
    assert date_sent.tzinfo is None
    assert date_sent == datetime(2026, 12, 4, 15, 43, 0)


def test_parse_missing_or_invalid_date_falls_back_to_utc_now():
    from app.imap_sync import _parse_email_message
    from app.timeutil import now_utc_naive

    before = now_utc_naive()
    _, _, _, _, _, date_sent, _, _, _ = _parse_email_message(_raw_email(None))
    after = now_utc_naive()
    assert date_sent.tzinfo is None
    assert before <= date_sent <= after

    _, _, _, _, _, date_sent, _, _, _ = _parse_email_message(
        _raw_email("not a date at all")
    )
    assert date_sent.tzinfo is None
    assert now_utc_naive() - date_sent < timedelta(minutes=1)


def test_api_serialises_dates_with_z_suffix(client: TestClient):
    from app.timeutil import iso_utc, to_utc_naive

    assert iso_utc(datetime(2026, 12, 4, 15, 43, 0)) == "2026-12-04T15:43:00Z"
    assert (
        iso_utc(datetime(2026, 12, 4, 10, 47, 26, tzinfo=__import__("datetime").timezone(timedelta(hours=-5))))
        == "2026-12-04T15:47:26Z"
    )
    assert to_utc_naive(datetime(2026, 12, 4, 10, 47, 26, tzinfo=__import__("datetime").timezone(timedelta(hours=-5)))) == datetime(
        2026, 12, 4, 15, 47, 26
    )

    # A UTC-header mail and a -0500 mail, both seeded as stored (naive UTC).
    utc_id = _insert_email("600", "UTC mail", date=datetime(2026, 12, 4, 15, 43, 0))
    est_id = _insert_email("601", "EST mail", date=datetime(2026, 12, 4, 15, 47, 26))

    resp = client.get(f"/emails/{utc_id}")
    assert resp.status_code == 200
    assert resp.json()["date_sent"] == "2026-12-04T15:43:00Z"
    assert resp.json()["archived_date"].endswith("Z")

    resp = client.get(f"/emails/{est_id}")
    assert resp.json()["date_sent"] == "2026-12-04T15:47:26Z"


def test_sync_status_and_stats_last_sync_have_z_suffix(client: TestClient):
    import app.sync_state as sync_state

    _insert_email("602", "Sync status TZ", date=datetime(2026, 12, 4, 15, 43, 0))
    sync_state.set_finished(synced=1, failed=0, highest_uid=602)

    resp = client.get("/sync/status")
    assert resp.status_code == 200
    body = resp.json()
    assert body["last_sync"].endswith("Z")
    assert body["finished_at"].endswith("Z")

    resp = client.get("/stats")
    assert resp.status_code == 200
    assert resp.json()["last_sync"].endswith("Z")


def test_date_filter_accepts_aware_z_values(client: TestClient):
    _insert_email("603", "Old TZ", date=datetime(2025, 1, 1))
    new_id = _insert_email("604", "New TZ", date=datetime(2026, 6, 1))

    # The frontend sends ISO with Z; the filter must compare UTC-to-UTC.
    resp = client.get("/emails", params={"date_from": "2026-01-01T00:00:00Z"})
    assert resp.status_code == 200
    assert [e["id"] for e in resp.json()["emails"]] == [new_id]

    resp = client.get(
        "/emails",
        params={"date_from": "2026-01-01T00:00:00Z", "date_to": "2026-12-31T23:59:59Z"},
    )
    assert [e["id"] for e in resp.json()["emails"]] == [new_id]


def test_mocked_sync_ingest_normalises_date_to_utc(monkeypatch, client: TestClient):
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
                return "OK", [
                    (b"1 (RFC822 {123}", _raw_email("Fri, 4 Dec 2026 15:43:00 +0000"))
                ]
            return "NO", []

        def logout(self):
            return "OK", [b"Logged out"]

    monkeypatch.setattr(imap_module, "_connect_imap", lambda: DummyIMAP())
    result = imap_module.sync_imap()
    assert result["synced"] == 1

    resp = client.get("/emails")
    assert resp.status_code == 200
    emails = resp.json()["emails"]
    assert len(emails) == 1
    # 15:43 UTC, not 15:43 local — serialised with Z so the browser
    # converts it to the viewer's timezone instead of reading it as local.
    assert emails[0]["date_sent"] == "2026-12-04T15:43:00Z"
    assert emails[0]["archived_date"].endswith("Z")


def test_update_email_works_and_keeps_fts_in_sync(client: TestClient):
    # Regression: the email_au FTS trigger used the FTS5 'delete' INSERT,
    # which fails with "SQL logic error" in this SQLite build, so ANY
    # UPDATE on emails aborted. The trigger now uses DELETE FROM.
    from app.database import engine
    from app.models import Email
    from sqlalchemy.orm import Session

    eid = _insert_email("901", "orig", date=datetime(2026, 1, 1))
    with Session(engine) as session:
        e = session.get(Email, eid)
        e.subject = "changed"
        session.commit()
        assert session.get(Email, eid).subject == "changed"
    resp = client.get("/search", params={"q": "changed"})
    assert resp.status_code == 200
    assert eid in [e["id"] for e in resp.json().get("emails", [])]
    resp = client.get("/search", params={"q": "orig"})
    assert eid not in [e["id"] for e in resp.json().get("emails", [])]


# 10. Discriminating /search regression tests for the date and tag filters
# (Phase 7 final fixes). Unlike the §6 tag test — where only one email
# matched q="New" anyway — these tests FAIL if the filter is removed:
# verified by temporarily deleting the apply_email_filters() call in
# search_archive() and watching both tests fail.
def test_search_tag_filter_is_discriminating(client: TestClient):
    from app.database import engine
    from app.models import Email, Tag
    from sqlalchemy.orm import Session

    tagged_id = _insert_email("700", "Archive budget report", date=datetime(2026, 3, 1))
    untagged_id = _insert_email("701", "Archive budget notes", date=datetime(2026, 3, 2))
    with Session(engine) as session:
        tag = Tag(name="Taxes")
        session.add(tag)
        # Hold the email in a variable: appending to .tags on a bare
        # session.get(...) temporary can GC the parent mid-append
        # (ObjectDereferencedError on Email.tags).
        email = session.get(Email, tagged_id)
        email.tags.append(tag)
        session.commit()

    # Sanity: the bare query matches both emails, so the tag filter is
    # the only thing that can separate them.
    resp = client.get("/search", params={"q": "archive"})
    assert resp.status_code == 200
    assert {e["id"] for e in resp.json().get("emails", [])} == {tagged_id, untagged_id}

    resp = client.get("/search", params={"q": "archive", "tag": "Taxes"})
    assert resp.status_code == 200
    assert [e["id"] for e in resp.json().get("emails", [])] == [tagged_id]


def test_search_date_filters_are_discriminating(client: TestClient):
    old_id = _insert_email("710", "Archive memo old", date=datetime(2025, 6, 1))
    mid_id = _insert_email("711", "Archive memo mid", date=datetime(2026, 6, 1))
    new_id = _insert_email("712", "Archive memo new", date=datetime(2026, 12, 1))

    # Sanity: the bare query matches all three, so only the date
    # filters can separate them.
    resp = client.get("/search", params={"q": "archive"})
    assert resp.status_code == 200
    assert {e["id"] for e in resp.json().get("emails", [])} == {old_id, mid_id, new_id}

    resp = client.get("/search", params={"q": "archive", "date_from": "2026-01-01"})
    assert resp.status_code == 200
    assert {e["id"] for e in resp.json().get("emails", [])} == {mid_id, new_id}

    resp = client.get("/search", params={"q": "archive", "date_to": "2026-06-30"})
    assert resp.status_code == 200
    assert {e["id"] for e in resp.json().get("emails", [])} == {old_id, mid_id}

    resp = client.get(
        "/search",
        params={"q": "archive", "date_from": "2026-01-01", "date_to": "2026-06-30"},
    )
    assert resp.status_code == 200
    assert [e["id"] for e in resp.json().get("emails", [])] == [mid_id]


# 11. OCR normalisation (Phase 7 final fixes). Root cause, verified
# empirically: CMYK/palette/RGBA images already worked — the old code
# converted them to RGB and pytesseract defaults a format-less image to
# PNG. What actually raised TypeError('Unsupported image format/type')
# is a file Pillow reports in a format outside pytesseract's
# SUPPORTED_FORMATS (TGA, ICO, ...), even with plain RGB pixels — the
# live ~6 MB ".jpg" is presumably such a file. The fix normalises every
# image to RGB/PNG before Tesseract, in both the OCR and thumbnail paths.
def _ocr_stub_with_prepare_check(seen: list):
    """A stand-in for pytesseract.image_to_string that reproduces
    pytesseract 0.3.13 prepare()'s format check exactly, without
    needing the tesseract binary (not installed in this VM)."""
    from pytesseract.pytesseract import SUPPORTED_FORMATS

    def stub(image):
        extension = "PNG" if not image.format else image.format
        if extension not in SUPPORTED_FORMATS:
            raise TypeError("Unsupported image format/type")
        seen.append((image.mode, image.format))
        return "HELLO OCR"

    return stub


def _make_test_image(tmp_path: Path, name: str, mode: str, fmt: str, **save_kwargs):
    from PIL import Image

    path = tmp_path / name
    # ICO entries must match a declared size.
    size = (32, 32) if fmt == "ICO" else (60, 20)
    if mode == "I;16":
        image = Image.new(mode, size, 30000)
    elif mode == "I":
        image = Image.new(mode, size, 128)
    elif mode == "F":
        image = Image.new(mode, size, 128.0)
    elif mode == "CMYK":
        image = Image.new(mode, size, (0, 100, 100, 0))
    elif mode == "RGBA":
        image = Image.new(mode, size, (255, 0, 0, 128))
    elif mode == "LA":
        image = Image.new(mode, size, (128, 255))
    elif mode == "P":
        image = Image.new(mode, size)
    else:
        image = Image.new(mode, size, "white")
    image.save(path, format=fmt, **save_kwargs)
    return path


def test_ocr_normalises_unsupported_formats(tmp_path: Path, monkeypatch):
    import app.attachment_pipeline as attachment_module
    from app.attachment_pipeline import extract_text_from_image

    seen: list = []
    monkeypatch.setattr(
        attachment_module.pytesseract,
        "image_to_string",
        _ocr_stub_with_prepare_check(seen),
    )

    # (mode, format, save kwargs) — TGA and ICO are the formats that
    # raised TypeError before the fix; the rest exercise every branch
    # of _normalize_image_for_ocr.
    cases = [
        ("RGB", "TGA", {}),
        ("RGB", "ICO", {"sizes": [(32, 32)]}),
        ("CMYK", "JPEG", {}),
        ("P", "PNG", {}),
        ("RGBA", "PNG", {}),
        ("LA", "PNG", {}),
        ("I;16", "PNG", {}),
        ("I", "PNG", {}),
        # Mode F cannot be written as PNG; TIFF supports it.
        ("F", "TIFF", {}),
    ]
    for i, (mode, fmt, kwargs) in enumerate(cases):
        path = _make_test_image(
            tmp_path, f"ocr-{i}.{fmt.lower()}", mode, fmt, **kwargs
        )
        seen.clear()
        assert extract_text_from_image(path) == "HELLO OCR", (mode, fmt)
        # Tesseract was handed a plain RGB/PNG image in every case.
        assert seen == [("RGB", "PNG")], (mode, fmt, seen)


def test_ocr_logs_mode_and_format_on_skip(tmp_path: Path, monkeypatch, caplog):
    import logging

    import app.attachment_pipeline as attachment_module
    from app.attachment_pipeline import extract_text_from_image

    def always_unsupported(image):
        raise TypeError("Unsupported image format/type")

    monkeypatch.setattr(
        attachment_module.pytesseract, "image_to_string", always_unsupported
    )
    path = _make_test_image(tmp_path, "plain.png", "RGB", "PNG")

    with caplog.at_level(logging.WARNING, logger="app.attachment_pipeline"):
        assert extract_text_from_image(path) == ""
    assert "mode=RGB" in caplog.text
    assert "format=PNG" in caplog.text


def test_process_pending_reprocesses_empty_ocr_text(client: TestClient, tmp_path: Path, monkeypatch):
    """The live Aug 8 Test JPG had extracted_text == "" (not NULL) with a
    thumbnail, so the old NULL-only pending filter never retried it on
    reprocess. Reprocessing must now give it OCR text, a real PNG
    thumbnail, and make it findable by attachment search."""
    import app.attachment_pipeline as attachment_module
    from app.attachment_pipeline import process_pending_attachments
    from app.database import engine
    from app.models import Attachment
    from sqlalchemy.orm import Session

    seen: list = []
    monkeypatch.setattr(
        attachment_module.pytesseract,
        "image_to_string",
        _ocr_stub_with_prepare_check(seen),
    )

    email_id = _insert_email("720", "Test", date=datetime(2026, 8, 8))
    # A TGA-format image saved under a .jpg name — the live JPG's
    # situation: Pillow reports a format Tesseract rejects.
    image_path = _make_test_image(tmp_path, "photo.jpg", "RGB", "TGA")
    with Session(engine) as session:
        attachment = Attachment(
            email_id=email_id,
            filename="photo.jpg",
            extension="jpg",
            mime_type="image/jpeg",
            size=image_path.stat().st_size,
            sha256="ocrreprocess720" + "c" * 40,
            file_path=str(image_path),
            # As in production: a thumbnail exists, OCR text is "".
            thumbnail_path="/archive/thumbnails/ocrreprocess720.png",
            extracted_text="",
        )
        session.add(attachment)
        session.commit()
        attachment_id = attachment.id

    result = process_pending_attachments()
    assert result["processed"] >= 1

    with Session(engine) as session:
        updated = session.get(Attachment, attachment_id)
        assert updated.extracted_text == "HELLO OCR"
        assert updated.thumbnail_path is not None
        thumbnail = Path(updated.thumbnail_path)
        assert thumbnail.exists()
        assert thumbnail.read_bytes()[:8] == b"\x89PNG\r\n\x1a\n"

    resp = client.get("/search", params={"q": "HELLO", "search_type": "attachment"})
    assert resp.status_code == 200
    assert attachment_id in [a["id"] for a in resp.json().get("attachments", [])]
