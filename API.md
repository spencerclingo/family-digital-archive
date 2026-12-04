# Family Digital Archive — API Reference (Summary)

This document summarizes the backend REST API and notes how `.eml.gz` files are stored and served.

Base URL: `https://<archive-domain>` through Caddy. Direct backend port publication is disabled in Docker Compose.

## Authentication

- `POST /auth/login` — Accepts `{"password":"..."}` and creates an HTTP-only family session cookie.
- `GET /auth/session` — Reports whether the current session is authenticated.
- `POST /auth/logout` — Deletes the family session cookie.

When `FAMILY_PASSWORD` is configured, API routes require a valid session cookie.

## Endpoints (summary)

- `GET /emails`
  - Paginated list of emails. Supports search & filter query params (subject, sender, date, tags).
  - Filters: `sender`, `recipient`, `folder`, `has_attachments`, `date_from`, `date_to` (ISO datetimes), `tag` (substring), `mime_type` (attachment MIME substring).

- `GET /emails/{id}`
  - Return detailed email metadata and parsed bodies (`body_text`, `body_html`), attachments list, and `eml_path` pointing to the stored compressed file (example: `/archive/emails/2026/08/email-20260808-161621-1.eml.gz`).

- `GET /emails/{id}/download`
  - Returns the original email file as stored in the archive. Currently the archive stores gzipped emails; this endpoint MUST return the `.eml.gz` blob with appropriate headers to prompt download (e.g. `Content-Type: application/gzip`, `Content-Disposition: attachment; filename="email-...eml.gz"`).
  - If you prefer to provide the raw `.eml` to the client, the endpoint can decompress the `.eml.gz` server-side and return `Content-Type: message/rfc822` with the uncompressed bytes.

- `GET /attachments/{id}`
  - Download the attachment file with `Content-Disposition: attachment` (images, PDFs, etc.).

- `GET /attachments/{id}/preview`
  - Stream the attachment inline for browser previews (especially PDFs and images).
  - Returns `404` when the attachment or stored file does not exist.

- `GET /attachments/{id}/thumbnail`
  - Stream a generated PNG thumbnail when one exists.
  - Returns `404` when the attachment has no thumbnail.

- `GET /attachments/{id}/details`
  - Return attachment metadata: filename, extension, MIME type, size, SHA-256 hash, thumbnail path, OCR text, email ID, and download URL.

- `GET /search`
  - Unified search across subject, body, OCR text, filenames, and tags. Uses SQLite FTS5.
  - Query parameters: `q`, `search_type` (`all`, `email`, or `attachment`), `page`, `per_page`, `date_from`, `date_to`, `tag`, `mime_type`, and `has_attachments`.
  - The response may include `emails`, `attachments`, `email_total`, and `attachment_total` for frontend pagination.

- `POST /sync`
  - Manually trigger an IMAP sync. Returns 202 `{"status": "started"}` immediately; the sync runs in a background task. Poll `GET /sync/status` for progress. Returns `{"status": "already_running"}` if a sync is already running.

- `GET /sync/status`
  - Real sync state: `status` (`idle` / `running` / `error`), `started_at`, `finished_at`, `synced`, `failed`, `last_error`, `last_sync`, `highest_uid`, `email_count`, `attachment_count`.

- `GET /stats` — Archive metrics (counts, storage used, last sync).
- `GET /tags` & `POST /tags` — Tag management.
- `POST /backup` — Trigger an encrypted backup of DB + archive. Returns a `.tar.gz.enc` file (Fernet encryption). The key is `BACKUP_ENCRYPTION_KEY` if set, otherwise a key generated on first use and stored at `<ARCHIVE_DIR>/backups/backup.key` (0600, excluded from backups). Without that key the backup cannot be restored.
- `POST /backup/verify` — Decrypt a backup and list its tar members, without restoring anything. Body: `{"backup_path": "<path>"}`.
- `POST /backup/restore` — Safely decrypt and extract a verified backup. Stop sync activity before restoration. Unsafe paths and links are rejected.

## Storage and Download Notes

- Emails are stored compressed as `.eml.gz` in `ARCHIVE_DIR/emails/YYYY/MM/` to save space and keep immutable, append-only archive files.
- The database `eml_path` field points to the stored path (use this to locate the file on disk).
- Serving options:
  - Serve `.eml.gz` directly (recommended): client receives compressed file and can decompress locally.
  - Decompress server-side on download: more convenient for clients but adds CPU and complexity.

## Decompressing `.eml.gz`
- Command-line (Linux/macOS):
```bash
gzip -d email-20260808-161621-1.eml.gz
```
- Python (read without writing):
```python
import gzip
with gzip.open('email-...eml.gz','rb') as fh:
    raw = fh.read()
```

## Notes for Phase 4 transition
- Attachment extraction and OCR pipelines should read and decompress `.eml.gz` files when parsing MIME parts.
- Since the storage abstraction is centralized in `backend/app/storage.py` and `imap_sync.py`, adding attachment extraction and OCR can reuse these helpers without modifying existing tables or file layouts.

If you want, I can also add a short example implementation of `GET /emails/{id}/download` that streams either the `.eml.gz` blob or the decompressed `.eml` on demand.