import sys
from pathlib import Path

import pytest

ROOT_DIR = Path(__file__).resolve().parents[1]
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))


@pytest.fixture(autouse=True)
def test_auth_secrets(monkeypatch):
    monkeypatch.setenv("FAMILY_PASSWORD", "pytest-family-password")
    monkeypatch.setenv("JWT_SECRET", "pytest-jwt-secret-with-enough-length")
    monkeypatch.setenv("HTTPS_ONLY_COOKIES", "false")
    monkeypatch.setenv("BACKUP_ENCRYPTION_KEY", "MDAwMDAwMDAwMDAwMDAwMDAwMDAwMDAwMDAwMDAwMDA=")
