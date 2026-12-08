"""Wipe badge: how long ago a server's name started announcing a wipe.

The server database (Forge) publishes ``wipe_reported_at`` (Unix seconds) and
``wipe_basis`` for servers whose name carries a wipe tag such as "WIPE 04/12"
or "FRESH WIPE":

- ``'date'``: the date written in the name, as midnight UTC of that day. It is
  a calendar day, not a moment, so it is shown and counted in UTC; local time
  would show the previous day west of UTC.
- ``'rename'``: the moment the name gained the tag. Shown in local time.

Display only: never used for filtering, sorting or ranking.
"""

from __future__ import annotations

import math
import time
from datetime import datetime, timezone

BASIS_DATE = "date"
BASIS_RENAME = "rename"
_BASES = (BASIS_DATE, BASIS_RENAME)

TIER_FRESH = "fresh"     # 0-7 days
TIER_RECENT = "recent"   # 8-30 days
TIER_STALE = "stale"     # over 30 days
FRESH_MAX_DAYS = 7
RECENT_MAX_DAYS = 30

_MONTHS = ("Jan", "Feb", "Mar", "Apr", "May", "Jun",
           "Jul", "Aug", "Sep", "Oct", "Nov", "Dec")


def parse_wipe(reported_at, basis) -> tuple[int, str] | None:
    """Validate the two DB values; anything unexpected means no badge."""
    if type(reported_at) is not int or reported_at <= 0:
        return None
    if basis not in _BASES:
        return None
    try:
        datetime.fromtimestamp(reported_at, tz=timezone.utc)
    except (OverflowError, OSError, ValueError):
        return None
    return reported_at, basis


def wipe_age_days(reported_at: int, basis: str, now: float | None = None) -> int:
    """Whole days since the wipe report, never negative."""
    now = time.time() if now is None else now
    if basis == BASIS_DATE:
        reported = datetime.fromtimestamp(reported_at, tz=timezone.utc).date()
        today = datetime.fromtimestamp(now, tz=timezone.utc).date()
        return max(0, (today - reported).days)
    return max(0, math.floor((now - reported_at) / 86400))


def wipe_age_tier(days: int) -> str:
    if days <= FRESH_MAX_DAYS:
        return TIER_FRESH
    if days <= RECENT_MAX_DAYS:
        return TIER_RECENT
    return TIER_STALE


def _ago(days: int) -> str:
    if days == 0:
        return "today"
    if days == 1:
        return "1 day ago"
    return f"{days} days ago"


def wipe_tooltip_text(reported_at: int, basis: str, now: float | None = None) -> str:
    days = wipe_age_days(reported_at, basis, now)
    if basis == BASIS_DATE:
        when = datetime.fromtimestamp(reported_at, tz=timezone.utc)
        detail = f"Wipe date in the server name: {when.day} {_MONTHS[when.month - 1]} {when.year}"
    else:
        when = datetime.fromtimestamp(reported_at)
        detail = (
            f"Wipe added to the server name on {when.day} {_MONTHS[when.month - 1]} "
            f"{when.year}, {when:%H:%M}"
        )
    return f"Last wipe reported {_ago(days)}\n{detail}"
