from datetime import datetime
from pathlib import Path

import pytest
from sqlalchemy import text
from sqlalchemy.orm import Session

from app.models import Email
from app.storage import init_archive_directories


@pytest.fixture(autouse=True)
def setup_test_db(tmp_path: Path, monkeypatch):
    test_archive_dir = tmp_path / "archive"
    monkeypatch.setattr("app.config.ARCHIVE_DIR", test_archive_dir, raising=False)
    monkeypatch.setattr(
        "app.config.DATABASE_URL",
        f"sqlite:///{test_archive_dir / 'database' / 'test_archive.db'}",
        raising=False,
    )

    from importlib import reload
    import app.database as db_module
    import app.models as models_module

    reload(db_module)
    reload(models_module)

    from app.database import init_db

    init_archive_directories()
    init_db()

    yield


def test_insert_email_and_search():
    from app.database import engine

    with Session(engine) as session:
        email = Email(
            gmail_uid="100",
            gmail_message_id="<message-100@example.com>",
            subject="Welcome to the archive",
            sender="sender@example.com",
            recipients="recipient@example.com",
            forwarded_by="",
            date_sent=datetime.utcnow(),
            archived_date=datetime.utcnow(),
            folder="Inbox",
            body_text="This is a test archive email.",
            body_html="<p>This is a test archive email.</p>",
            eml_path="/archive/emails/2026/08/test.eml.gz",
            hash="dummyhash1234567890abcdef1234567890abcdef1234567890abcdef1234567890",
        )
        session.add(email)
        session.commit()

        session.execute(
            text(
                "INSERT INTO email_fts(rowid, subject, sender, recipients, body_text, body_html) "
                "VALUES (:rowid, :subject, :sender, :recipients, :body_text, :body_html)"
            ),
            {
                "rowid": email.id,
                "subject": email.subject,
                "sender": email.sender,
                "recipients": email.recipients,
                "body_text": email.body_text,
                "body_html": email.body_html,
            },
        )
        session.commit()

        result = session.execute(
            text(
                "SELECT e.id, e.subject FROM emails e "
                "JOIN email_fts f ON f.rowid = e.id "
                "WHERE email_fts MATCH :query"
            ),
            {"query": "archive"},
        ).fetchone()

        assert result is not None
        assert result.subject == "Welcome to the archive"
