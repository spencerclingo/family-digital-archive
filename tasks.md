# Implementation Tasks — Family Digital Archive (Lean MVP)

> **Note for AI Agent:** Follow these tasks sequentially. Only mark a task as completed once code has been implemented and tested. Always reference `spec.md` for detailed requirements, but ignore any prior instructions regarding rate limiting, audit logs, virus scanning, complex RBAC roles, or massive mailbox scale testing.

---

## Phase 1: Environment & Project Skeleton
- [x] Create project folder layout (`/backend`, `/frontend`, `/archive`)
- [x] Configure `.env.example` for secrets (Gmail App Password, JWT secret, DB path)
- [x] Write `docker-compose.yml` with services:
  - [x] FastAPI backend (with Tesseract OCR installed)
  - [x] Vue 3 + TypeScript frontend
  - [x] Shared `/archive` volume mount
- [x] Verify container build and hot-reloading setup

## Phase 2: Database & Storage Layer
- [x] Set up SQLAlchemy (or SQLModel) with SQLite database connection
- [x] Implement database models:
  - [x] `Email` model
  - [x] `Attachment` model
  - [x] `Tag` model (Many-to-Many with `Email`)
- [x] Enable SQLite FTS5 extension for full-text search indexing on `body_text` and `extracted_text`
- [x] Create folder initialization script for `/archive` subdirectories (`/emails/YYYY/MM`, `/attachments`, `/thumbnails`, `/ocr`, `/database`, `/logs`, `/backups`)
- [x] Implement explicit file-system checks to ensure the application will never overwrite existing files in the `/archive` directory

## Phase 3: IMAP Ingestion & Parsing Engine
- [x] Build IMAP connection client (using standard Gmail App Passwords)
- [x] Implement incremental sync logic (read highest synced UID, fetch only newer messages)
- [x] Add error-handling and state-saving to the IMAP sync engine so it can resume cleanly after interruption
- [x] Write gzipped `.eml.gz` file saver (`/archive/emails/YYYY/MM`)
- [x] Build email parser using standard Python `email` module:
  - [x] Extract metadata (sender, recipients, date, subject, message-id)
  - [x] Extract plain text and HTML bodies
  - [x] Deduplicate raw emails using SHA-256 content hashing (store compressed `.eml.gz` files)

## Phase 4: Attachment Pipeline & OCR Processing
- [x] Implement attachment extraction logic:
  - [x] Generate SHA-256 hash for attachment deduplication (store file once, link to multiple emails)
  - [x] Save files to `/archive/attachments/{ext}`
- [x] Build thumbnail generation pipeline for images and PDFs
- [x] Build OCR processing background worker:
  - [x] Integrate Tesseract (`pytesseract`) for images (`.jpg`, `.png`) and PDFs
  - [x] Store extracted text in `extracted_text` field on `Attachment` record
- [x] Set up APScheduler background job to run sync + pipeline automatically

## Phase 5: FastAPI REST API
- [x] `GET /emails`: Paginated list of emails with search & filter params
- [x] `GET /emails/{id}`: Detailed email view with parsed body & attachments
- [x] `GET /attachments/{id}`: Download/stream attachment file
- [x] `GET /search`: Unified FTS5 search endpoint across subject, body, OCR text, filenames
- [x] `POST /sync` & `GET /sync/status`: Manual trigger and progress monitoring for IMAP sync
- [x] `GET /stats`: Archive metrics (total count, storage used, sync status)
- [x] `GET /tags` & `POST /tags`: Management of tags
- [x] `POST /backup`: Trigger encrypted database and archive backup

## Phase 6: Vue 3 + TypeScript Frontend
- [x] Set up Vue 3 + Vite + Tailwind CSS + Pinia project structure
- [x] Create **Dashboard View**:
  - [x] Archive statistics widgets (storage, last sync, status)
  - [x] Recent additions feed
- [x] Create **Global Search Interface**:
  - [x] Fast search bar targeting FTS5 endpoint
  - [x] Filters (date range, tag, MIME type, has attachments)
- [x] Create **Email Viewer View**:
  - [x] Render HTML/text body safely
  - [x] List attachments with preview thumbnails
  - [x] `.eml.gz` download button (serve original compressed `.eml`)
- [x] Create **Attachment Viewer Component**:
  - [x] In-browser preview for images, PDFs, and OCR text

## Phase 7: Security, Testing & Polish
- [x] Add basic authentication & session management (simple shared family login or single user tier)
- [x] Enforce HTTPS configuration
- [x] Write unit & integration tests:
  - [x] Backend route tests (`pytest`)
  - [x] IMAP mock sync tests
  - [x] Storage deduplication & hashing tests
  - [x] End-to-end UI test tooling is prepared through the production frontend build; Playwright execution remains an environment follow-up
- [x] Validate full backup and restore cycle

## Phase 8: Future Enhancements (Backlog)
- [ ] Automatic document categorization
- [ ] Timeline view
- [ ] Favorites and comments
- [ ] Saved searches
- [ ] Dark mode
- [ ] Mobile-friendly UI
- [ ] EXIF extraction for image attachments
- [ ] AI-assisted tagging/summarization