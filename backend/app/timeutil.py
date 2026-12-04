"""UTC datetime helpers.

The database stores datetimes in naive ``DateTime`` columns, and by
convention those naive values are **UTC**. That convention was not
enforced before: ``imap_sync`` stored the wall-clock time from an
email's ``Date`` header (e.g. ``15:43`` from a ``+0000`` header, or
``10:47`` from a ``-0500`` header) with the offset stripped, and the
API serialised it with ``isoformat()`` and no timezone marker. The
frontend's ``new Date(value)`` then read it as *local* time, so a
Google mail dated ``15:43 +0000`` (10:43 EST) displayed as 15:43 EST
— five hours ahead, in the future.

Rules going forward:
- Every datetime written to the DB is naive UTC (see :func:`to_utc_naive`).
- Every datetime leaving the API is ISO 8601 with an explicit ``Z``
  suffix (see :func:`iso_utc`), so ``new Date()`` parses it as UTC
  and converts to the viewer's local time correctly.
- Datetimes coming *in* as filters (``date_from`` / ``date_to``) are
  normalised to naive UTC before being compared with the DB column,
  so an aware ``...Z`` value from the frontend does not get compared
  against a naive column.
"""
from __future__ import annotations

from datetime import datetime, timezone

UTC = timezone.utc


def now_utc_naive() -> datetime:
    """Current time as a naive datetime in UTC (replaces ``datetime.utcnow()``)."""
    return datetime.now(UTC).replace(tzinfo=None)


def now_utc_iso() -> str:
    """Current time as an ISO 8601 string with a ``Z`` suffix, e.g. ``2026-12-04T15:43:00Z``."""
    return iso_utc(now_utc_naive())


def to_utc_naive(value: datetime | None) -> datetime | None:
    """Convert *value* to a naive datetime in UTC, or ``None``.

    Aware datetimes are converted (``10:47 -0500`` -> ``15:47`` UTC).
    Naive datetimes are assumed to already be UTC — this is the case
    for a ``Date`` header with no offset, and for values already
    produced by :func:`now_utc_naive`.
    """
    if value is None:
        return None
    if value.tzinfo is not None:
        return value.astimezone(UTC).replace(tzinfo=None)
    return value


def iso_utc(value: datetime | str | None) -> str | None:
    """Serialise *value* as ISO 8601 in UTC with a ``Z`` suffix, or ``None``.

    Accepts a naive datetime (treated as UTC), an aware datetime
    (converted to UTC), or a string that is already an ISO timestamp
    (passed through, adding ``Z`` if it has no timezone marker).
    """
    if value is None:
        return None
    if isinstance(value, str):
        if not value:
            return None
        if value.endswith(("Z", "+00:00")):
            return value
        # A naive ISO string from the DB is UTC by convention.
        try:
            return iso_utc(datetime.fromisoformat(value))
        except ValueError:
            return value
    naive_utc = to_utc_naive(value)
    if naive_utc is None:
        return None
    return naive_utc.isoformat() + "Z"
