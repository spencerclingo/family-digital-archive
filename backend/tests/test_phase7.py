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

    import app.config as config
    import app.auth as auth
    import app.database as database
    import app.storage as storage
    import app.api as api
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

    assert phase7_client.get("/stats").status_code == 200
    assert phase7_client.get("/auth/session").status_code == 200

    assert phase7_client.post("/auth/logout").status_code == 200
    assert phase7_client.get("/stats").status_code == 401


def test_restore_round_trip(phase7_client):
    phase7_client.post("/auth/login", json={"password": "family-test-password"})
    created = phase7_client.post("/backup")
    assert created.status_code == 200

    backup_file = Path(created.json()["backup_path"])
    restored = phase7_client.post("/backup/restore", json={"backup_path": str(backup_file)})
    assert restored.status_code == 200
    assert restored.json()["status"] == "restored"
