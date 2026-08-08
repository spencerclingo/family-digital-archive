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
            CREATE VIRTUAL TABLE IF NOT EXISTS attachment_fts
            USING fts5(
                filename,
                extracted_text
            );
            """
        )
    )


def init_db() -> None:
    archive_db_dir = ARCHIVE_DIR / "database"
    archive_db_dir.mkdir(parents=True, exist_ok=True)
    Base.metadata.create_all(bind=engine)
    with engine.begin() as connection:
        _create_fts_tables(connection)
