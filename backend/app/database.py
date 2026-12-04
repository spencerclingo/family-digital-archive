from __future__ import annotations

from pathlib import Path
from sqlalchemy import create_engine, event
from sqlalchemy.engine import Engine
from sqlalchemy.orm import sessionmaker, declarative_base

from .config import DATABASE_URL, ARCHIVE_DIR

Base = declarative_base()
engine = create_engine(DATABASE_URL, connect_args={"check_same_thread": False})
SessionLocal = sessionmaker(bind=engine, autoflush=False, autocommit=False)

@event.listens_for(Engine, "connect")
def _enable_sqlite_fts5(dbapi_connection, connection_record):
    cursor = dbapi_connection.cursor()
    cursor.execute("PRAGMA foreign_keys=ON")
    cursor.execute("PRAGMA journal_mode=WAL")
    cursor.execute("PRAGMA synchronous=NORMAL")
    cursor.execute("PRAGMA temp_store=MEMORY")
    cursor.close()


from sqlalchemy import text


def _create_fts_tables(connection) -> None:
    # The UPDATE triggers used to use the FTS5 'delete' INSERT command,
    # which fails with "SQL logic error" in this SQLite build — any
    # UPDATE on emails/attachments aborted. Drop them so existing
    # databases get the fixed DELETE-based triggers below on startup.
    connection.execute(text("DROP TRIGGER IF EXISTS email_au"))
    connection.execute(text("DROP TRIGGER IF EXISTS attachment_au"))
    connection.execute(
        text(
            """
            CREATE VIRTUAL TABLE IF NOT EXISTS email_fts
            USING fts5(
                subject,
                sender,
                recipients,
                body_text,
                body_html
            );
            """
        )
    )
    connection.execute(
        text(
            """
            CREATE TRIGGER IF NOT EXISTS email_ai AFTER INSERT ON emails BEGIN
                INSERT INTO email_fts(rowid, subject, sender, recipients, body_text, body_html)
                VALUES (new.id, new.subject, new.sender, new.recipients, new.body_text, new.body_html);
            END;
            """
        )
    )
    connection.execute(
        text(
            """
            CREATE TRIGGER IF NOT EXISTS email_ad AFTER DELETE ON emails BEGIN
                DELETE FROM email_fts WHERE rowid = old.id;
            END;
            """
        )
    )
    connection.execute(
        text(
            """
            CREATE TRIGGER IF NOT EXISTS email_au AFTER UPDATE ON emails BEGIN
                DELETE FROM email_fts WHERE rowid = old.id;
                INSERT INTO email_fts(rowid, subject, sender, recipients, body_text, body_html)
                VALUES (new.id, new.subject, new.sender, new.recipients, new.body_text, new.body_html);
            END;
            """
        )
    )
    connection.execute(
        text(
            """
            CREATE VIRTUAL TABLE IF NOT EXISTS attachment_fts
            USING fts5(
                filename,
                extracted_text
            );
            """
        )
    )
    connection.execute(
        text(
            """
            CREATE TRIGGER IF NOT EXISTS attachment_ai AFTER INSERT ON attachments BEGIN
                INSERT INTO attachment_fts(rowid, filename, extracted_text)
                VALUES (new.id, new.filename, new.extracted_text);
            END;
            """
        )
    )
    connection.execute(
        text(
            """
            CREATE TRIGGER IF NOT EXISTS attachment_ad AFTER DELETE ON attachments BEGIN
                DELETE FROM attachment_fts WHERE rowid = old.id;
            END;
            """
        )
    )
    connection.execute(
        text(
            """
            CREATE TRIGGER IF NOT EXISTS attachment_au AFTER UPDATE ON attachments BEGIN
                DELETE FROM attachment_fts WHERE rowid = old.id;
                INSERT INTO attachment_fts(rowid, filename, extracted_text)
                VALUES (new.id, new.filename, new.extracted_text);
            END;
            """
        )
    )


def init_db() -> None:
    archive_db_dir = ARCHIVE_DIR / "database"
    archive_db_dir.mkdir(parents=True, exist_ok=True)
    Base.metadata.create_all(bind=engine)
    with engine.begin() as connection:
        _create_fts_tables(connection)
        columns = connection.exec_driver_sql("PRAGMA table_info(emails)").fetchall()
        if not any(column[1] == "deleted_at" for column in columns):
            connection.execute(text("ALTER TABLE emails ADD COLUMN deleted_at DATETIME"))
