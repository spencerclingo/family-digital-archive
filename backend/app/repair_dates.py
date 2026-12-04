"""Repair ``date_sent`` for rows synced before the timezone fix.

Before the fix, ``imap_sync`` stored the wall-clock time from an
email's ``Date`` header with the offset stripped, so a mail dated
``15:43 +0000`` was stored as naive ``15:43`` and later displayed as
15:43 local time (5h ahead in EST). The offset was lost at ingest,
so the stored value alone cannot be corrected — but the original
``Date`` header is still in the stored ``.eml.gz`` file, so it can be
re-parsed and the row updated to the correct UTC instant.

Run from the backend directory (or inside the container):

    python -m app.repair_dates            # dry run: report only, change nothing
    python -m app.repair_dates --apply    # actually update date_sent

Only ``date_sent`` is touched; ``archived_date`` is a sync-time
timestamp, not a mail date, and is left alone. Rows whose ``.eml.gz``
is missing, or whose ``Date`` header is missing/invalid, are reported
as skipped/failed and left unchanged.
"""
from __future__ import annotations

import argparse
import gzip
import sys
from datetime import datetime
from email import message_from_bytes
from email import policy
from email.utils import parsedate_to_datetime
from pathlib import Path

from sqlalchemy.orm import Session

from . import config as config_module
from .models import Email
from .storage import ensure_safe_path
from .timeutil import to_utc_naive


def date_from_eml(eml_path: Path) -> datetime | None:
    """Re-read the ``Date`` header from a stored ``.eml`` / ``.eml.gz`` file.

    Returns the date normalised to naive UTC, or ``None`` if the file
    cannot be read or has no parseable ``Date`` header.
    """
    try:
        raw = eml_path.read_bytes()
    except OSError:
        return None
    if eml_path.suffix == ".gz" or raw[:2] == b"\x1f\x8b":
        try:
            raw = gzip.decompress(raw)
        except (OSError, EOFError):
            return None
    try:
        message = message_from_bytes(raw, policy=policy.default)
        date_header = message.get("Date")
        if not date_header:
            return None
        return to_utc_naive(parsedate_to_datetime(date_header))
    except Exception:
        return None


def repair_dates(session: Session, *, dry_run: bool = True) -> dict:
    """Re-parse ``Date`` from each email's ``.eml.gz`` and fix ``date_sent``.

    Returns ``{"checked": n, "updated": [...], "unchanged": n,
    "skipped": [...], "failed": [...]}`` where ``updated`` entries are
    ``(email_id, old_iso, new_iso)``. In dry-run mode nothing is
    written; with ``dry_run=False`` changed rows are committed.
    """
    result: dict = {"checked": 0, "updated": [], "unchanged": 0, "skipped": [], "failed": []}
    emails = session.query(Email).order_by(Email.id).all()
    for email in emails:
        result["checked"] += 1
        try:
            safe_path = ensure_safe_path(Path(email.eml_path), [config_module.ARCHIVE_DIR])
        except ValueError:
            result["failed"].append((email.id, "eml_path outside archive"))
            continue
        if not safe_path.exists():
            result["failed"].append((email.id, f"missing file: {email.eml_path}"))
            continue
        corrected = date_from_eml(safe_path)
        if corrected is None:
            result["skipped"].append((email.id, "no parseable Date header"))
            continue
        if email.date_sent == corrected:
            result["unchanged"] += 1
            continue
        result["updated"].append(
            (
                email.id,
                email.date_sent.isoformat() if email.date_sent else None,
                corrected.isoformat() + "Z",
            )
        )
        if not dry_run:
            email.date_sent = corrected
    if not dry_run and result["updated"]:
        session.commit()
    return result


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--apply", action="store_true", help="Write corrections (default is dry run)")
    args = parser.parse_args(argv)
    from .database import SessionLocal

    with SessionLocal() as session:
        result = repair_dates(session, dry_run=not args.apply)
    print(f"Checked {result['checked']} emails.")
    print(f"Unchanged: {result['unchanged']}.")
    for email_id, old, new in result["updated"]:
        print(f"  email {email_id}: {old} -> {new}{' (would update)' if not args.apply else ''}")
    for email_id, reason in result["skipped"]:
        print(f"  email {email_id}: skipped ({reason})")
    for email_id, reason in result["failed"]:
        print(f"  email {email_id}: failed ({reason})")
    if not args.apply and result["updated"]:
        print("Dry run — nothing was changed. Re-run with --apply to write the corrections.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
