# Family Digital Archive — Installation & Manual Sync Guide

This document shows how to run and manually test the IMAP sync script and the backend services.

**Prerequisites**
- Docker & Docker Compose installed
- Python 3.11 (for local runs)
- A Gmail archive account with IMAP enabled and an App Password
- Ensure the `ARCHIVE_DIR` is writable by the backend container (default: `/archive`)

**Important**: Do NOT commit secrets. Keep `.env` out of version control.

**Key files & env**
- `backend/app/imap_sync.py` — IMAP sync implementation
- `backend/app/main.py` — `POST /sync` endpoint wired to `sync_imap()`
- `.env` (.env.example) — runtime configuration, e.g. `GMAIL_EMAIL`, `GMAIL_APP_PASSWORD`, `DATABASE_URL`, `ARCHIVE_DIR`

Example `.env` values (DO NOT commit):

GMAIL_EMAIL=archive.clingo.nc@gmail.com
GMAIL_APP_PASSWORD=your_app_password_here
DATABASE_URL=sqlite:////archive/database/archive.db
ARCHIVE_DIR=/archive
BACKEND_HOST=0.0.0.0
BACKEND_PORT=8000


## Option A — Recommended: Run with Docker Compose

1. Build and start services (detached):
```bash
docker compose up --build -d
```

2. Trigger a manual sync from your host (runs `sync_imap()` inside a throwaway backend container):
```bash
docker compose run --rm backend python -c "from app.imap_sync import sync_imap; import json; print(json.dumps(sync_imap()))"
```

3. Or call the running HTTP endpoint (backend must be running):
```bash
curl -X POST http://localhost:8000/sync
```

4. See backend logs if anything fails:
```bash
docker compose logs backend --tail=200
```

## Option B — Run interactively inside the backend container

1. Start a shell in the backend image and run the sync interactively:
```bash
docker compose run --rm backend sh
# then inside the container shell
python -c "from app.imap_sync import sync_imap; import json; print(json.dumps(sync_imap()))"
```

## Option C — Run locally using a Python virtual environment

1. Create and activate a venv, then install requirements:
```bash
python -m venv .venv
# Windows PowerShell
.venv\Scripts\Activate.ps1
# Unix
# source .venv/bin/activate

pip install -r backend/requirements.txt
```

2. Export or set the required environment variables (ensure paths are correct for your OS):
```bash
# Windows (PowerShell)
$env:ARCHIVE_DIR = 'C:\path\to\archive'
$env:GMAIL_EMAIL = 'archive.clingo.nc@gmail.com'
$env:GMAIL_APP_PASSWORD = 'your_app_password'
$env:DATABASE_URL = 'sqlite:///C:/path/to/archive/database/archive.db'
```

3. Run the sync:
```bash
python -c "from app.imap_sync import sync_imap; import json; print(json.dumps(sync_imap()))"
```


## Verification steps (after running a sync)
- Confirm a raw `.eml` file exists under the archive folder:
  - `ARCHIVE_DIR/emails/YYYY/MM/email-... .eml`
- Check the DB for a new `emails` row (example with sqlite3):
```bash
sqlite3 ./archive/database/archive.db "SELECT id, subject, gmail_uid, hash FROM emails ORDER BY id DESC LIMIT 5;"
```
- Confirm FTS entries (if applicable) by querying the `email_fts` virtual table.
- Inspect backend logs for exceptions or errors.


## Run tests
- Run tests inside the container:
```bash
docker compose run --rm backend pytest -q
```

- Run tests locally (after installing requirements in venv):
```bash
pytest -q
```


## Troubleshooting notes
- If `sqlite3.OperationalError: unable to open database file` appears, ensure `ARCHIVE_DIR` is mounted and that `DATABASE_URL` points to the mounted path (container: `/archive/database/archive.db`).
- If IMAP login fails, verify IMAP is enabled for the Gmail account and that you are using an App Password (not the account password when 2FA is enabled).
- If files are missing, check that the backend user has write permission to `ARCHIVE_DIR`.


## Quick summary
- Docker Compose is the recommended way to run the stack for parity and correct environment.
- Use the `docker compose run --rm backend python -c "from app.imap_sync import sync_imap; ..."` command to execute a one-off sync.
- Verify by checking `./archive` for `.eml` files and by inspecting the SQLite DB.

## Security and HTTPS

Set these values in `.env` before deployment:

```text
FAMILY_PASSWORD=a-long-random-shared-password
JWT_SECRET=another-long-random-session-signing-secret
HTTPS_ONLY_COOKIES=true
BACKUP_ENCRYPTION_KEY=a-generated-fernet-key
ARCHIVE_DOMAIN=archive.example.com
```

Docker Compose provides Caddy HTTPS termination on ports 80 and 443. Backend and frontend containers are reachable only through the Docker network and Caddy. Keep the backup encryption key separate from the archive.

## Backup restore

Stop sync activity before restoring. Use the authenticated `/backup/verify` and `/backup/restore` API endpoints after creating a backup. Restore validates paths and rejects symbolic links or devices.

## Required authentication configuration

`FAMILY_PASSWORD_HASH` (recommended) or `FAMILY_PASSWORD` plus `JWT_SECRET` are required. The backend refuses to start or issue login sessions when credentials are missing or `JWT_SECRET` retains its public placeholder value.

To migrate from plaintext, generate a bcrypt hash and store only the hash in `.env`:

```bash
python -c "from passlib.hash import bcrypt; print(bcrypt.hash('your-strong-family-password'))"
```

Set `FAMILY_PASSWORD_HASH` to the generated `$2b$...` value, remove `FAMILY_PASSWORD`, and restart the backend.

Generate separate secrets with:

```bash
python -c "import secrets; print(secrets.token_urlsafe(48))"
python -c "from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())"
```

After a backup restore, restart the container stack before accepting traffic:

```bash
docker compose restart backend
```

A pre-restore database copy is created under `/archive/backups/pre-restore-<timestamp>/archive.db`. Keep that snapshot until verification is complete.

**Trash retention**: Trash is manual-only. Emails remain in Trash until restored or permanently deleted from Maintenance. There is no scheduled automatic purge.
