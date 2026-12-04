import importlib
from pathlib import Path

import pytest
from cryptography.fernet import Fernet
from fastapi.testclient import TestClient


@pytest.fixture
def phase7_client(tmp_path, monkeypatch):
    archive = tmp_path / "archive"
    monkeypatch.setenv("ARCHIVE_DIR", str(archive))
    monkeypatch.setenv("DATABASE_URL", f"sqlite:///{archive / 'database' / 'archive.db'}")
    monkeypatch.setenv("FAMILY_PASSWORD", "family-test-password")
    monkeypatch.setenv("JWT_SECRET", "phase7-test-secret")
    monkeypatch.setenv("BACKUP_ENCRYPTION_KEY", Fernet.generate_key().decode())
    monkeypatch.setenv("HTTPS_ONLY_COOKIES", "false")

    import app.config as config
    import app.auth as auth
    import app.database as database
    import app.storage as storage
    import app.clean_api as api
    import app.main as main
    import app.backup as backup
    import app.models as models

    importlib.reload(config)
    importlib.reload(auth)
    importlib.reload(storage)
    importlib.reload(database)
    importlib.reload(api)
    importlib.reload(backup)
    importlib.reload(models)
    importlib.reload(main)

    storage.init_archive_directories()
    database.init_db()
    return TestClient(main.app, raise_server_exceptions=False)


def test_login_cookie_and_protected_route(phase7_client):
    assert phase7_client.get("/stats").status_code == 401
    assert phase7_client.post("/auth/login", json={"password": "wrong"}).status_code == 401

    login = phase7_client.post("/auth/login", json={"password": "family-test-password"})
    assert login.status_code == 200
    assert "family_archive_session" in login.cookies

    protected = phase7_client.get("/stats")
    assert protected.status_code == 200
    assert phase7_client.get("/auth/session").status_code == 200

    assert phase7_client.post("/auth/logout").status_code == 200
    assert phase7_client.get("/stats").status_code == 401


def test_default_jwt_secret_is_rejected(tmp_path, monkeypatch):
    monkeypatch.setenv("FAMILY_PASSWORD", "valid-password")
    monkeypatch.setenv("JWT_SECRET", "replace-me-with-a-secure-random-string")

    import app.config as config
    importlib.reload(config)

    with pytest.raises(RuntimeError, match="JWT_SECRET"):
        config.validate_auth_config()


def test_missing_family_password_is_rejected(tmp_path, monkeypatch):
    monkeypatch.setenv("FAMILY_PASSWORD", "")
    monkeypatch.setenv("JWT_SECRET", "valid-long-jwt-secret")

    import app.config as config
    importlib.reload(config)

    with pytest.raises(RuntimeError, match="FAMILY_PASSWORD"):
        config.validate_auth_config()


def test_expired_session_cookie_is_rejected(phase7_client):
    import app.auth as auth
    import hashlib
    import hmac

    payload = auth._b64('{"sub":"family","exp":0}'.encode())
    signature = hmac.new(auth.JWT_SECRET.encode(), payload.encode(), hashlib.sha256).digest()
    expired = f"{payload}.{auth._b64(signature)}"

    phase7_client.cookies.set(auth.COOKIE_NAME, expired)
    assert phase7_client.get("/stats").status_code == 401


def test_wrong_secret_session_is_rejected(phase7_client):
    import app.auth as auth
    import hashlib
    import hmac
    import json

    payload = auth._b64(json.dumps({"sub": "family", "exp": 4102444800}, separators=(",", ":")).encode())
    signature = hmac.new(b"wrong-secret", payload.encode(), hashlib.sha256).digest()
    forged = f"{payload}.{auth._b64(signature)}"

    phase7_client.cookies.set(auth.COOKIE_NAME, forged)
    assert phase7_client.get("/stats").status_code == 401


def test_restore_round_trip(phase7_client):
    phase7_client.post("/auth/login", json={"password": "family-test-password"})
    created = phase7_client.post("/backup")
    assert created.status_code == 200

    backup_file = Path(created.json()["backup_path"])
    restored = phase7_client.post("/backup/restore", json={"backup_path": str(backup_file)})
    assert restored.status_code == 200
    assert restored.json()["status"] == "restored"


def test_restore_rejects_wrong_key(phase7_client, monkeypatch):
    phase7_client.post("/auth/login", json={"password": "family-test-password"})
    created = phase7_client.post("/backup")
    backup_file = Path(created.json()["backup_path"])

    monkeypatch.setenv("BACKUP_ENCRYPTION_KEY", Fernet.generate_key().decode())
    monkeypatch.setenv("HTTPS_ONLY_COOKIES", "false")
    import app.backup as backup
    importlib.reload(backup)

    response = phase7_client.post("/backup/restore", json={"backup_path": str(backup_file)})
    assert response.status_code == 400


def test_restore_rejects_outside_archive_path(phase7_client, tmp_path):
    phase7_client.post("/auth/login", json={"password": "family-test-password"})
    outside = tmp_path / "outside.tar.gz.enc"
    outside.write_bytes(b"not-a-backup")

    response = phase7_client.post("/backup/restore", json={"backup_path": str(outside)})
    assert response.status_code == 400 or response.status_code == 404


def test_restore_rejects_unsafe_tar_member(phase7_client):
    import io
    import tarfile
    import app.backup as backup

    phase7_client.post("/auth/login", json={"password": "family-test-password"})
    plain = io.BytesIO()
    with tarfile.open(fileobj=plain, mode="w:gz") as tar:
        unsafe = tarfile.TarInfo("../../outside.txt")
        payload = b"unsafe"
        unsafe.size = len(payload)
        tar.addfile(unsafe, io.BytesIO(payload))

    from app.config import ARCHIVE_DIR
    enc_path = ARCHIVE_DIR / "backups" / "unsafe.tar.gz.enc"
    enc_path.write_bytes(backup._fernet().encrypt(plain.getvalue()))

    response = phase7_client.post("/backup/restore", json={"backup_path": str(enc_path)})
    assert response.status_code == 400


def test_soft_delete_trash_restore_and_tombstone(phase7_client):
    from app.database import engine
    from app.models import Email, DeletedEmail
    from sqlalchemy.orm import Session
    from datetime import datetime

    phase7_client.post("/auth/login", json={"password": "family-test-password"})
    with Session(engine) as db:
        email = Email(
            gmail_uid="9001", gmail_message_id="<delete-phase7@example.com>",
            subject="Delete me", sender="sender@example.com", recipients="recipient@example.com",
            forwarded_by="", date_sent=datetime.utcnow(), archived_date=datetime.utcnow(),
            folder="INBOX", body_text="body", body_html="<p>body</p>",
            eml_path="/archive/emails/2026/12/delete.eml.gz", hash="a" * 64,
        )
        db.add(email)
        db.commit()
        email_id = email.id

    deleted = phase7_client.request("DELETE", "/emails/%d" % email_id, json={"confirm": "DELETE"})
    assert deleted.status_code == 200

    trash = phase7_client.get("/emails/trash")
    assert any(item["id"] == email_id for item in trash.json()["emails"])

    restored = phase7_client.post("/emails/%d/restore" % email_id)
    assert restored.status_code == 200


def test_reset_requires_confirmation_and_rejects_running_sync(phase7_client):
    phase7_client.post("/auth/login", json={"password": "family-test-password"})
    missing = phase7_client.post("/admin/reset-database")
    assert missing.status_code == 400

    import app.sync_state as sync_state
    sync_state.set_running()
    running = phase7_client.post("/admin/reset-database", json={"confirm": "RESET"})
    assert running.status_code == 409
    sync_state.set_finished(synced=0, failed=0, highest_uid=0)


def test_permanent_delete_requires_confirmation(phase7_client):
    phase7_client.post("/auth/login", json={"password": "family-test-password"})
    response = phase7_client.request("DELETE", "/emails/999999/forever", json={"confirm": "wrong"})
    assert response.status_code == 400


def test_reset_requires_authentication(phase7_client):
    response = phase7_client.post("/admin/reset-database", json={"confirm": "RESET"})
    assert response.status_code == 401


def test_permanent_delete_creates_tombstone(phase7_client):
    phase7_client.post("/auth/login", json={"password": "family-test-password"})
    from app.database import engine
    from app.models import Email, DeletedEmail
    from sqlalchemy.orm import Session
    from datetime import datetime

    with Session(engine) as db:
        email = Email(gmail_uid="9101", gmail_message_id="<permanent@example.com>", subject="Permanent", sender="sender@example.com", recipients="recipient@example.com", forwarded_by="", date_sent=datetime.utcnow(), archived_date=datetime.utcnow(), folder="INBOX", body_text="body", body_html="<p>body</p>", eml_path="/archive/emails/2026/12/permanent.eml.gz", hash="b" * 64)
        db.add(email)
        db.commit()
        email_id = email.id

    response = phase7_client.request("DELETE", f"/emails/{email_id}/forever", json={"confirm": "DELETE FOREVER"})
    assert response.status_code == 200
    with Session(engine) as db:
        assert db.query(Email).filter_by(id=email_id).first() is None
        tombstone = db.query(DeletedEmail).filter_by(gmail_uid="9101").first()
        assert tombstone is not None
        assert tombstone.hash == "b" * 64


def test_restore_removes_tombstone(phase7_client):
    phase7_client.post("/auth/login", json={"password": "family-test-password"})
    from app.database import engine
    from app.models import Email, DeletedEmail
    from sqlalchemy.orm import Session
    from datetime import datetime

    with Session(engine) as db:
        email = Email(gmail_uid="9102", gmail_message_id="<restore@example.com>", subject="Restore", sender="sender@example.com", recipients="recipient@example.com", forwarded_by="", date_sent=datetime.utcnow(), archived_date=datetime.utcnow(), folder="INBOX", body_text="body", body_html="<p>body</p>", eml_path="/archive/emails/2026/12/restore.eml.gz", hash="c" * 64)
        db.add(email)
        db.commit()
        email_id = email.id

    phase7_client.request("DELETE", f"/emails/{email_id}", json={"confirm": "DELETE"})
    with Session(engine) as db:
        assert db.query(DeletedEmail).filter_by(gmail_uid="9102").first() is not None

    assert phase7_client.post(f"/emails/{email_id}/restore").status_code == 200
    with Session(engine) as db:
        assert db.query(DeletedEmail).filter_by(gmail_uid="9102").first() is None


def test_successful_reset_creates_empty_db(phase7_client, monkeypatch, tmp_path):
    phase7_client.post("/auth/login", json={"password": "family-test-password"})
    import gzip

    import app.imap_sync as imap_sync
    import app.main as main
    from app.database import engine
    from app.models import Email
    from sqlalchemy.orm import Session
    from datetime import datetime

    archive = tmp_path / "archive"
    # Stale files left over from before the reset, as in the live bug
    # (Dec 2026): the reset dropped the DB rows but left the .eml.gz
    # files on disk, so the resync refused to overwrite them and every
    # mail was skipped. The refetch below re-saves the *same* .eml.gz
    # filename, so this test fails with FileExistsError if the reset
    # stops clearing the content directories.
    stale_eml = archive / "emails" / "2026" / "12" / "email-20261204-154726-11.eml.gz"
    stale_eml.parent.mkdir(parents=True, exist_ok=True)
    stale_eml.write_bytes(gzip.compress(b"stale pre-reset email"))
    stale_attachment = archive / "attachments" / "2026" / "12" / "stale.bin"
    stale_attachment.parent.mkdir(parents=True, exist_ok=True)
    stale_attachment.write_bytes(b"stale attachment")
    stale_thumbnail = archive / "thumbnails" / "stale.jpg"
    stale_thumbnail.parent.mkdir(parents=True, exist_ok=True)
    stale_thumbnail.write_bytes(b"stale thumbnail")
    stale_ocr = archive / "ocr" / "stale.txt"
    stale_ocr.parent.mkdir(parents=True, exist_ok=True)
    stale_ocr.write_text("stale ocr")
    # backups/ must NOT be cleared by the reset.
    keep = archive / "backups" / "keep-me.txt"
    keep.parent.mkdir(parents=True, exist_ok=True)
    keep.write_text("do not delete")
    # imap_sync is not reloaded by the fixture, so point its ARCHIVE_DIR
    # at this test's tmp archive for the mocked refetch below.
    monkeypatch.setattr(imap_sync, "ARCHIVE_DIR", archive)

    with Session(engine) as db:
        db.add(Email(gmail_uid="9201", gmail_message_id="<reset@example.com>", subject="Reset", sender="sender@example.com", recipients="recipient@example.com", forwarded_by="", date_sent=datetime.utcnow(), archived_date=datetime.utcnow(), folder="INBOX", body_text="body", body_html="<p>body</p>", eml_path="/archive/reset.eml.gz", hash="d" * 64))
        db.commit()

    def mock_refetch():
        # Re-save the same .eml.gz filename the stale file used, via the
        # real _save_raw_eml() that raised FileExistsError in production.
        saved = imap_sync._save_raw_eml(
            b"refetched email bytes",
            datetime(2026, 12, 4, 15, 47, 26),
            "email-20261204-154726-11.eml.gz",
        )
        with Session(engine) as db:
            db.add(Email(gmail_uid="9202", gmail_message_id="<refetched@example.com>", subject="Refetched", sender="sender@example.com", recipients="recipient@example.com", forwarded_by="", date_sent=datetime.utcnow(), archived_date=datetime.utcnow(), folder="INBOX", body_text="body", body_html="<p>body</p>", eml_path=str(saved), hash="e" * 64))
            db.commit()
        return {"synced": 1, "highest_uid": 9202}

    monkeypatch.setattr(main, "_run_sync_job", mock_refetch)
    response = phase7_client.post("/admin/reset-database", json={"confirm": "RESET"})
    assert response.status_code == 200, response.json()
    assert response.json()["status"] == "reset"

    # The stale content files are gone, the backup sentinel survived,
    # and the refetch re-saved the .eml.gz at the same path (with new
    # content — proving the reset cleared it first).
    assert not stale_attachment.exists()
    assert not stale_thumbnail.exists()
    assert not stale_ocr.exists()
    assert keep.exists()
    assert stale_eml.exists()
    assert gzip.decompress(stale_eml.read_bytes()) == b"refetched email bytes"
    assert set(response.json()["cleared_directories"]) == {
        "emails",
        "attachments",
        "thumbnails",
        "ocr",
    }

    with Session(engine) as db:
        assert db.query(Email).filter_by(gmail_uid="9201").first() is None
        assert db.query(Email).filter_by(gmail_uid="9202").first() is not None


def test_bcrypt_family_password_hash_authenticates(tmp_path, monkeypatch):
    from passlib.hash import bcrypt

    password_hash = bcrypt.hash("bcrypt-family-password")
    monkeypatch.setenv("FAMILY_PASSWORD", "")
    monkeypatch.setenv("FAMILY_PASSWORD_HASH", password_hash)
    monkeypatch.setenv("JWT_SECRET", "phase7-test-secret")

    import app.config as config
    import app.auth as auth
    importlib.reload(config)
    importlib.reload(auth)

    assert auth.verify_family_password("bcrypt-family-password") is True
    assert auth.verify_family_password("wrong-password") is False


# Mocked-sync tombstone tests (Phase 7 final fixes). The DeletedEmail
# tombstone is created on delete and sync_imap skips by UID and by hash;
# these tests prove that behaviour end to end with a mocked IMAP server.
# Verified discriminating: removing both tombstone checks from sync_imap
# makes test_tombstone_blocks_sync_until_removed fail (the mail syncs
# straight back in). Removing only the UID check does NOT fail it,
# because the hash check is a redundant second defence.
def _tombstone_raw_message(uid: str, subject: str) -> tuple[bytes, str]:
    import hashlib
    from email.message import EmailMessage

    message = EmailMessage()
    message["Subject"] = subject
    message["From"] = "sender@example.com"
    message["To"] = "recipient@example.com"
    message["Message-ID"] = f"<tombstone-{uid}@example.com>"
    message["Date"] = "Fri, 4 Dec 2026 15:43:00 +0000"
    message.set_content("Tombstone test body.")
    raw = message.as_bytes()
    return raw, hashlib.sha256(raw).hexdigest()


class _SingleMessageIMAP:
    """Minimal IMAP stand-in that always offers one fixed message."""

    def __init__(self, uid: str, raw: bytes):
        self._uid = uid
        self._raw = raw

    def login(self, user, password):
        return "OK", [b"Logged in"]

    def select(self, folder):
        return "OK", [b"1"]

    def uid(self, command, *args):
        if command == "SEARCH":
            return "OK", [self._uid.encode()]
        if command == "FETCH":
            return "OK", [(f"{self._uid} (RFC822 {{123}}".encode(), self._raw)]
        return "NO", []

    def logout(self):
        return "OK", [b"Logged out"]


def _seed_tombstone_email(engine, uid: str, email_hash: str) -> int:
    from datetime import datetime

    from app.models import Email
    from sqlalchemy.orm import Session

    with Session(engine) as db:
        email = Email(
            gmail_uid=uid,
            gmail_message_id=f"<tombstone-{uid}@example.com>",
            subject="Tombstone test mail",
            sender="sender@example.com",
            recipients="recipient@example.com",
            forwarded_by="",
            date_sent=datetime.utcnow(),
            archived_date=datetime.utcnow(),
            folder="INBOX",
            body_text="Tombstone test body.",
            body_html="<p>Tombstone test body.</p>",
            eml_path=f"/archive/emails/2026/12/tombstone-{uid}.eml.gz",
            hash=email_hash,
        )
        db.add(email)
        db.commit()
        return email.id


def test_tombstone_blocks_sync_until_removed(phase7_client, monkeypatch):
    phase7_client.post("/auth/login", json={"password": "family-test-password"})
    import app.imap_sync as imap_sync
    from app.config import ARCHIVE_DIR
    from app.database import engine
    from app.models import DeletedEmail, Email
    from sqlalchemy.orm import Session

    raw, email_hash = _tombstone_raw_message("9301", "Tombstone test mail")
    email_id = _seed_tombstone_email(engine, "9301", email_hash)

    response = phase7_client.request(
        "DELETE", f"/emails/{email_id}/forever", json={"confirm": "DELETE FOREVER"}
    )
    assert response.status_code == 200
    with Session(engine) as db:
        assert db.query(Email).filter_by(id=email_id).first() is None
        assert db.query(DeletedEmail).filter_by(gmail_uid="9301").first() is not None

    monkeypatch.setattr(
        imap_sync, "_connect_imap", lambda: _SingleMessageIMAP("9301", raw)
    )
    monkeypatch.setattr(imap_sync, "ARCHIVE_DIR", ARCHIVE_DIR)

    result = imap_sync.sync_imap()
    assert result["synced"] == 0
    with Session(engine) as db:
        assert db.query(Email).filter_by(gmail_uid="9301").first() is None

    # Restoring a mail clears its tombstone; there is no restore endpoint
    # for a permanently deleted mail, so clear it directly, as restore
    # does for a soft-deleted one.
    with Session(engine) as db:
        db.query(DeletedEmail).filter_by(gmail_uid="9301").delete()
        db.commit()

    result = imap_sync.sync_imap()
    assert result["synced"] == 1
    with Session(engine) as db:
        restored = db.query(Email).filter_by(gmail_uid="9301").first()
        assert restored is not None
        assert restored.subject == "Tombstone test mail"


def test_soft_delete_restore_does_not_duplicate_on_sync(phase7_client, monkeypatch):
    phase7_client.post("/auth/login", json={"password": "family-test-password"})
    import app.imap_sync as imap_sync
    from app.config import ARCHIVE_DIR
    from app.database import engine
    from app.models import Email
    from sqlalchemy.orm import Session

    raw, email_hash = _tombstone_raw_message("9302", "Tombstone test mail")
    email_id = _seed_tombstone_email(engine, "9302", email_hash)

    deleted = phase7_client.request(
        "DELETE", f"/emails/{email_id}", json={"confirm": "DELETE"}
    )
    assert deleted.status_code == 200

    monkeypatch.setattr(
        imap_sync, "_connect_imap", lambda: _SingleMessageIMAP("9302", raw)
    )
    monkeypatch.setattr(imap_sync, "ARCHIVE_DIR", ARCHIVE_DIR)

    result = imap_sync.sync_imap()
    assert result["synced"] == 0
    with Session(engine) as db:
        rows = db.query(Email).filter_by(gmail_uid="9302").all()
        assert len(rows) == 1
        assert rows[0].deleted_at is not None

    restored = phase7_client.post(f"/emails/{email_id}/restore")
    assert restored.status_code == 200

    result = imap_sync.sync_imap()
    assert result["synced"] == 0
    with Session(engine) as db:
        rows = db.query(Email).filter_by(gmail_uid="9302").all()
        assert len(rows) == 1
        assert rows[0].deleted_at is None


# Backup restore hot-reload tests (no-restart restore). A restore replaces
# archive.db on disk while the backend keeps running; these tests prove
# the API serves the restored data afterwards with no process restart,
# that a later sync still works, and that a failed hot-reload rolls back
# to the pre-restore snapshot instead of serving a half-restored DB.
def _seed_backup_email(engine, uid: str, subject: str, hash_char: str) -> int:
    from datetime import datetime

    from app.models import Email
    from sqlalchemy.orm import Session

    with Session(engine) as db:
        email = Email(
            gmail_uid=uid,
            gmail_message_id=f"<backup-{uid}@example.com>",
            subject=subject,
            sender="sender@example.com",
            recipients="recipient@example.com",
            forwarded_by="",
            date_sent=datetime.utcnow(),
            archived_date=datetime.utcnow(),
            folder="INBOX",
            body_text="body",
            body_html="<p>body</p>",
            eml_path=f"/archive/emails/2026/12/backup-{uid}.eml.gz",
            hash=hash_char * 64,
        )
        db.add(email)
        db.commit()
        return email.id


def test_restore_hot_reloads_and_serves_restored_data_without_restart(
    phase7_client, monkeypatch
):
    from app.database import engine
    from app.models import Email
    from sqlalchemy.orm import Session

    phase7_client.post("/auth/login", json={"password": "family-test-password"})
    _seed_backup_email(engine, "9001", "Before restore", "f")

    created = phase7_client.post("/backup")
    assert created.status_code == 200
    backup_file = Path(created.json()["backup_path"])

    # Mail synced after the backup was taken: it must be gone after restore.
    _seed_backup_email(engine, "9002", "After backup", "e")

    restored = phase7_client.post("/backup/restore", json={"backup_path": str(backup_file)})
    assert restored.status_code == 200, restored.json()
    assert restored.json()["status"] == "restored"
    assert restored.json()["restart_required"] is False
    assert restored.json()["highest_uid"] == 9001

    # No process restart happened (same TestClient / same process): the API
    # must already serve the restored database.
    listing = phase7_client.get("/emails?page=1&per_page=50")
    assert listing.status_code == 200
    subjects = [item["subject"] for item in listing.json()["emails"]]
    assert "Before restore" in subjects
    assert "After backup" not in subjects

    stats = phase7_client.get("/stats")
    assert stats.json()["total_emails"] == 1

    status = phase7_client.get("/sync/status")
    assert status.json()["highest_uid"] == 9001

    with Session(engine) as db:
        assert db.query(Email).filter_by(gmail_uid="9001").first() is not None
        assert db.query(Email).filter_by(gmail_uid="9002").first() is None

    # A subsequent (mocked) sync still works against the hot-reloaded DB.
    import app.imap_sync as imap_sync
    from app.config import ARCHIVE_DIR

    raw, _ = _tombstone_raw_message("9003", "Synced after restore")
    monkeypatch.setattr(
        imap_sync, "_connect_imap", lambda: _SingleMessageIMAP("9003", raw)
    )
    monkeypatch.setattr(imap_sync, "ARCHIVE_DIR", ARCHIVE_DIR)
    result = imap_sync.sync_imap()
    assert result["synced"] == 1
    with Session(engine) as db:
        synced = db.query(Email).filter_by(gmail_uid="9003").first()
        assert synced is not None
        assert synced.subject == "Synced after restore"


def test_restore_hot_reload_failure_rolls_back_to_snapshot(
    phase7_client, monkeypatch
):
    # Proof the hot-reload is real, not just the flag flipped: make the
    # first init_db() after the file swap fail. The restore must roll the
    # DB files back to the pre-restore snapshot, reload that, return a
    # 500, and keep serving the pre-restore data.
    from app.database import engine

    phase7_client.post("/auth/login", json={"password": "family-test-password"})
    _seed_backup_email(engine, "9011", "Keep me", "d")

    created = phase7_client.post("/backup")
    assert created.status_code == 200
    backup_file = Path(created.json()["backup_path"])
    _seed_backup_email(engine, "9012", "After backup", "c")

    import app.database as database

    original_init_db = database.init_db
    calls = {"count": 0}

    def failing_init_db_once():
        calls["count"] += 1
        if calls["count"] == 1:
            raise RuntimeError("simulated init failure")
        return original_init_db()

    monkeypatch.setattr(database, "init_db", failing_init_db_once)

    response = phase7_client.post("/backup/restore", json={"backup_path": str(backup_file)})
    assert response.status_code == 500, response.json()
    assert response.json()["restart_required"] is True
    assert calls["count"] == 2  # failed once, then re-ran for the rollback

    listing = phase7_client.get("/emails?page=1&per_page=50")
    subjects = [item["subject"] for item in listing.json()["emails"]]
    assert "Keep me" in subjects
    assert "After backup" in subjects
    assert phase7_client.get("/stats").json()["total_emails"] == 2


def test_list_backups_lists_only_encrypted_backups(phase7_client):
    from app.config import ARCHIVE_DIR

    phase7_client.post("/auth/login", json={"password": "family-test-password"})
    created = phase7_client.post("/backup")
    assert created.status_code == 200

    # backup.key and a pre-restore snapshot exist in backups/ but must
    # never be offered as restorable backups. (No backup.key is created
    # when BACKUP_ENCRYPTION_KEY is set, as in tests, so write a dummy.)
    (ARCHIVE_DIR / "backups" / "backup.key").write_bytes(b"dummy-key")
    snapshot = ARCHIVE_DIR / "backups" / "pre-restore-test" / "archive.db"
    snapshot.parent.mkdir(parents=True, exist_ok=True)
    snapshot.write_bytes(b"snapshot")

    response = phase7_client.get("/backup")
    assert response.status_code == 200
    backups = response.json()["backups"]
    assert len(backups) == 1
    entry = backups[0]
    assert entry["name"].endswith(".tar.gz.enc")
    assert entry["backup_path"].endswith(entry["name"])
    assert entry["size_bytes"] > 0
    assert entry["modified"]
    assert all("backup.key" not in b["name"] for b in backups)
    assert all("pre-restore" not in b["name"] for b in backups)
