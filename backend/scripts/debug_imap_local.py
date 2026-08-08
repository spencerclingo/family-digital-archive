from pathlib import Path
import tempfile
import importlib
import os
import sqlite3

# Ensure we import local backend package
import sys
sys.path.insert(0, 'backend')

from app import config
from app.storage import init_archive_directories
from app.database import init_db, engine
from app.imap_sync import sync_imap

# Prepare temp archive
tmp = Path(tempfile.mkdtemp())
print('tmp archive:', tmp)
config.ARCHIVE_DIR = tmp
config.DATABASE_URL = f"sqlite:///{tmp / 'database' / 'test_archive.db'}"

# Reload DB modules so they pick up new DATABASE_URL
importlib.reload(importlib.import_module('app.database'))
importlib.reload(importlib.import_module('app.models'))

# Initialize directories and DB
init_archive_directories()
init_db()

# Define DummyIMAP like in tests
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

# Monkeypatch connection
import app.imap_sync as imap_sync_mod
imap_sync_mod._connect_imap = lambda: DummyIMAP()

# Run sync and print result
result = sync_imap()
print('sync result:', result)

# List saved files
for p in (tmp / 'emails').rglob('*'):
    print('saved file:', p)

# Show DB rows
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
