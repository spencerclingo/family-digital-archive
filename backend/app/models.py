from __future__ import annotations

from datetime import datetime
from typing import List

from sqlalchemy import (
    Column,
    DateTime,
    ForeignKey,
    Integer,
    String,
    Table,
    Text,
    UniqueConstraint,
)
from sqlalchemy.orm import Mapped, relationship

from .database import Base
from .timeutil import now_utc_naive

email_tag_association = Table(
    "email_tag_association",
    Base.metadata,
    Column("email_id", ForeignKey("emails.id"), primary_key=True),
    Column("tag_id", ForeignKey("tags.id"), primary_key=True),
)

class Email(Base):
    __tablename__ = "emails"

    id: Mapped[int] = Column(Integer, primary_key=True, index=True)
    gmail_uid: Mapped[str] = Column(String(255), nullable=False, unique=True)
    gmail_message_id: Mapped[str] = Column(String(512), nullable=False, unique=True)
    subject: Mapped[str] = Column(String(1024), nullable=True)
    sender: Mapped[str] = Column(String(1024), nullable=True)
    recipients: Mapped[str] = Column(Text, nullable=True)
    forwarded_by: Mapped[str] = Column(String(1024), nullable=True)
    date_sent: Mapped[datetime] = Column(DateTime, nullable=True)
    # Naive datetimes in this table are UTC by convention (see timeutil).
    archived_date: Mapped[datetime] = Column(DateTime, default=now_utc_naive)
    folder: Mapped[str] = Column(String(255), nullable=True)
    body_text: Mapped[str] = Column(Text, nullable=True)
    body_html: Mapped[str] = Column(Text, nullable=True)
    eml_path: Mapped[str] = Column(String(2048), nullable=False)
    hash: Mapped[str] = Column(String(64), nullable=False, unique=True)
    deleted_at: Mapped[datetime | None] = Column(DateTime, nullable=True, default=None, index=True)

    attachments: Mapped[List["Attachment"]] = relationship(
        "Attachment",
        back_populates="email",
        cascade="all, delete-orphan",
    )
    tags: Mapped[List["Tag"]] = relationship(
        "Tag",
        secondary=email_tag_association,
        back_populates="emails",
    )

class Attachment(Base):
    __tablename__ = "attachments"

    id: Mapped[int] = Column(Integer, primary_key=True, index=True)
    email_id: Mapped[int] = Column(Integer, ForeignKey("emails.id"), nullable=False)
    filename: Mapped[str] = Column(String(1024), nullable=False)
    extension: Mapped[str] = Column(String(64), nullable=False)
    mime_type: Mapped[str] = Column(String(255), nullable=False)
    size: Mapped[int] = Column(Integer, nullable=False)
    sha256: Mapped[str] = Column(String(64), nullable=False, index=True)
    file_path: Mapped[str] = Column(String(2048), nullable=False)
    thumbnail_path: Mapped[str] = Column(String(2048), nullable=True)
    extracted_text: Mapped[str] = Column(Text, nullable=True)

    email: Mapped[Email] = relationship("Email", back_populates="attachments")

class Tag(Base):
    __tablename__ = "tags"

    id: Mapped[int] = Column(Integer, primary_key=True, index=True)
    name: Mapped[str] = Column(String(128), nullable=False, unique=True)

    emails: Mapped[List[Email]] = relationship(
        "Email",
        secondary=email_tag_association,
        back_populates="tags",
    )

class DeletedEmail(Base):
    __tablename__ = "deleted_emails"

    id: Mapped[int] = Column(Integer, primary_key=True)
    gmail_uid: Mapped[str | None] = Column(String(255), nullable=True, unique=True, index=True)
    gmail_message_id: Mapped[str | None] = Column(String(512), nullable=True, unique=True, index=True)
    hash: Mapped[str | None] = Column(String(64), nullable=True, unique=True, index=True)
    deleted_at: Mapped[datetime] = Column(DateTime, nullable=False, default=now_utc_naive)
