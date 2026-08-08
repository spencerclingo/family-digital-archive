from pathlib import Path
import tempfile
import importlib
import os
import sqlite3
import sys
sys.path.insert(0, 'backend')

import app.config as config

# Prepare tmp archive dir
tmp = Path(tempfile.mkdtemp())
print('tmp archive:', tmp)

# Set config values as the test fixture would
config.ARCHIVE_DIR = tmp
config.DATABASE_URL = f"sqlite:///{tmp / 'database' / 'test_archive.db'}"

# Reload database and models so they pick up the new config
import app.database as db_module
import app.models as models_module
importlib.reload(db_module)
importlib.reload(models_module)

from app.database import init_db
from app.storage import init_archive_directories

# Initialize
init_archive_directories()
init_db()

# DummyIMAP same as test
class DummyIMAP:
    def login(self, user, password):
        return "OK", [b"Logged in"]

    def select(self, folder):
        return "OK", [b"1"]

    def uid(self, command, *args):
        if command == "SEARCH":
            return "OK", [b"1"]
        if command == "FETCH":
            from email.message import EmailMessage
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

import app.imap_sync as imap_sync_mod
# Ensure we reload imap_sync to pick up any module-level changes
importlib.reload(imap_sync_mod)

# Monkeypatch connect
imap_sync_mod._connect_imap = lambda: DummyIMAP()

# Run sync
result = imap_sync_mod.sync_imap()
print('sync result:', result)

# show files and db rows
for p in (tmp / 'emails').rglob('*'):
    print('saved file:', p)

db_path = tmp / 'database' / 'test_archive.db'
print('db file exists:', db_path.exists())
conn = sqlite3.connect(db_path)
cur = conn.cursor()
try:
    cur.execute('SELECT id, subject, gmail_uid, hash FROM emails')
    rows = cur.fetchall()
    print('emails rows:', rows)
finally:
    conn.close()
