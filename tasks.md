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
- [ ] Set up SQLAlchemy (or SQLModel) with SQLite database connection
- [ ] Implement database models:
  - [ ] `Email` model
  - [ ] `Attachment` model
  - [ ] `Tag` model (Many-to-Many with `Email`)
- [ ] Enable SQLite FTS5 extension for full-text search indexing on `body_text` and `extracted_text`
- [ ] Create folder initialization script for `/archive` subdirectories (`/emails/YYYY/MM`, `/attachments`, `/thumbnails`, `/ocr`, `/database`, `/logs`, `/backups`)
- [ ] Implement explicit file-system checks to ensure the application will never overwrite existing files in the `/archive` directory

## Phase 3: IMAP Ingestion & Parsing Engine
- [ ] Build IMAP connection client (using standard Gmail App Passwords)
- [ ] Implement incremental sync logic (read highest synced UID, fetch only newer messages)
- [ ] Add error-handling and state-saving to the IMAP sync engine so it can resume cleanly after interruption
- [ ] Write raw `.eml` file saver (`/archive/emails/YYYY/MM`)
- [ ] Build email parser using standard Python `email` module:
  - [ ] Extract metadata (sender, recipients, date, subject, message-id)
  - [ ] Extract plain text and HTML bodies
  - [ ] Deduplicate raw emails using SHA-256 content hashing

## Phase 4: Attachment Pipeline & OCR Processing
- [ ] Implement attachment extraction logic:
  - [ ] Generate SHA-256 hash for attachment deduplication (store file once, link to multiple emails)
  - [ ] Save files to `/archive/attachments/{ext}`
- [ ] Build thumbnail generation pipeline for images and PDFs
- [ ] Build OCR processing background worker:
  - [ ] Integrate Tesseract (`pytesseract`) for images (`.jpg`, `.png`) and PDFs
  - [ ] Store extracted text in `extracted_text` field on `Attachment` record
- [ ] Set up APScheduler background job to run sync + pipeline automatically

## Phase 5: FastAPI REST API
- [ ] `GET /emails`: Paginated list of emails with search & filter params
- [ ] `GET /emails/{id}`: Detailed email view with parsed body & attachments
- [ ] `GET /attachments/{id}`: Download/stream attachment file
- [ ] `GET /search`: Unified FTS5 search endpoint across subject, body, OCR text, filenames
- [ ] `POST /sync` & `GET /sync/status`: Manual trigger and progress monitoring for IMAP sync
- [ ] `GET /stats`: Archive metrics (total count, storage used, sync status)
- [ ] `GET /tags` & `POST /tags`: Management of tags
- [ ] `POST /backup`: Trigger encrypted database and archive backup

## Phase 6: Vue 3 + TypeScript Frontend
- [ ] Set up Vue 3 + Vite + Tailwind CSS + Pinia project structure
- [ ] Create **Dashboard View**:
  - [ ] Archive statistics widgets (storage, last sync, status)
  - [ ] Recent additions feed
- [ ] Create **Global Search Interface**:
  - [ ] Fast search bar targeting FTS5 endpoint
  - [ ] Filters (date range, tag, MIME type, has attachments)
- [ ] Create **Email Viewer View**:
  - [ ] Render HTML/text body safely
  - [ ] List attachments with preview thumbnails
  - [ ] `.eml` download button
- [ ] Create **Attachment Viewer Component**:
  - [ ] In-browser preview for images, PDFs, and OCR text

## Phase 7: Security, Testing & Polish
- [ ] Add basic authentication & session management (simple shared family login or single user tier)
- [ ] Enforce HTTPS configuration
- [ ] Write unit & integration tests:
  - [ ] Backend route tests (`pytest`)
  - [ ] IMAP mock sync tests
  - [ ] Storage deduplication & hashing tests
  - [ ] End-to-end UI tests
- [ ] Validate full backup and restore cycle

## Phase 8: Future Enhancements (Backlog)
- [ ] Automatic document categorization
- [ ] Timeline view
- [ ] Favorites and comments
- [ ] Saved searches
- [ ] Dark mode
- [ ] Mobile-friendly UI
- [ ] EXIF extraction for image attachments
- [ ] AI-assisted tagging/summarization