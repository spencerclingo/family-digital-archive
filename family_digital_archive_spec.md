# Clingo Family Digital Archive -- AI Agent Specification

## Vision

Build a self-hosted **Family Digital Archive**. The family forwards
important emails to a dedicated Gmail account
(e.g., `archive.clingo@gmail.com`). The server automatically
downloads, indexes, and preserves every email and attachment for
long-term storage and search.

The Gmail inbox is only an ingestion point. The home server is the
permanent source of truth.

## Goals

-   Preserve emails exactly as received (`.eml`).
-   Extract attachments and metadata.
-   OCR supported documents.
-   Provide a modern web interface for browsing and searching.
-   Support a small, trusted group of family members.

## High-Level Architecture

```text
Family Members
      │
      ▼
Dedicated Gmail Archive Account
      │
   IMAP Sync
      │
      ▼
Email Parser
      ├── Metadata
      ├── Body
      ├── Attachments
      ├── OCR
      └── Hashing
      │
      ▼
SQLite
      │
      ▼
FastAPI API
      │
      ▼
Vue 3 Web Application
```

## Recommended Tech Stack

-   Backend: FastAPI
-   Frontend: Vue 3 + TypeScript
-   Database: SQLite (with SQLAlchemy or SQLModel)
-   Search: SQLite FTS5
-   OCR: Tesseract
-   Background jobs: APScheduler
-   Containers: Docker Compose

## Storage Layout

```text
/archive
  /emails/YYYY/MM
  /attachments/{pdf,jpg,png,docx,zip}
  /thumbnails
  /ocr
  /database
  /logs
  /backups
```

**Crucial Constraint:** Never overwrite existing files in the archive directory.

## Database

### Email

-   id
-   gmail_uid
-   gmail_message_id
-   subject
-   sender
-   recipients
-   forwarded_by
-   date_sent
-   archived_date
-   folder
-   body_text
-   body_html
-   eml_path
-   hash

### Attachment

-   id
-   email_id
-   filename
-   extension
-   mime_type
-   size
-   sha256
-   thumbnail_path
-   extracted_text

### Tags

Many-to-many with Email. Suggested tags: 
- Taxes 
- House 
- Insurance 
- Medical 
- Travel 
- School 
- Warranty 
- Receipts

## Synchronization

1.  Connect securely via IMAP.
2.  Authenticate (using standard Gmail App Passwords).
3.  Read highest synced UID.
4.  Fetch only newer messages.
5.  Save raw `.eml`.
6.  Parse metadata/body.
7.  Extract attachments.
8.  Hash files for deduplication.
9.  OCR supported documents.
10. Update database.
11. Log completion.
12. Resume cleanly after interruption.

## Attachment Pipeline

```text
Download
 ↓
SHA-256 (Deduplication)
 ↓
Store
 ↓
Thumbnail
 ↓
OCR
 ↓
Metadata
```

Store duplicate files only once while linking them to every referencing
email.

## Search

Support: 
- Subject 
- Sender 
- Recipient 
- Email body 
- OCR text 
- Filename 
- Tags 
- Date range 
- MIME type 
- Size 
- Hash

## UI

### Dashboard

-   Archive stats
-   Storage used
-   Last sync
-   Sync failures
-   Recent additions

### Email Viewer

-   Metadata
-   HTML/plain text
-   Attachments
-   Download original .eml

### Attachment Viewer

Preview images, PDFs, and text.

### Global Search

Unified search across emails, attachments, and OCR.

## API

-   GET /emails
-   GET /emails/{id}
-   GET /attachments/{id}
-   GET /search
-   POST /sync
-   GET /sync/status
-   GET /stats
-   GET /tags
-   POST /tags
-   POST /backup

## Security

-   HTTPS configuration
-   Simple shared family login / single user authentication tier
-   Environment-managed secrets (`.env`)
-   Encrypted backups

## Testing

-   Backend unit tests (`pytest`)
-   Integration tests
-   IMAP mock sync tests
-   End-to-end UI tests
-   Backup/restore validation

## Future Enhancements

-   Automatic document categorization
-   Timeline view
-   Favorites and comments
-   Saved searches
-   Dark mode
-   Mobile-friendly UI
-   EXIF extraction
-   AI-assisted tagging/summarization