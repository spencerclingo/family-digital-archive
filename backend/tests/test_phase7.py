import importlib
from pathlib import Path

import pytest
from cryptography.fernet import Fernet
from fastapi.testclient import TestClient


@pytest.fixture
def phase7_client(tmp_path, monkeypatch):
    archive = tmp_path / "archive"
    monkeypatch.setenv("ARCHIVE_DIR", str(archive))
    monkeypatch.setenv("DATABASE_URL", f"sqlite:///{archive / 'database' / 'test.db'}")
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
    running = phase7_client.post("/admin/reset-database", params={"confirm": "RESET"})
    assert running.status_code == 409
    sync_state.set_finished(synced=0, failed=0, highest_uid=0)


def test_permanent_delete_requires_confirmation(phase7_client):
    phase7_client.post("/auth/login", json={"password": "family-test-password"})
    response = phase7_client.request("DELETE", "/emails/999999/forever", json={"confirm": "wrong"})
    assert response.status_code == 400
