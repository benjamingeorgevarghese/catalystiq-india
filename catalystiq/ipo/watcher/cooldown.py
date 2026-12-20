"""Back off politely when NSE refuses a feed. Pure code: it reads fetch-log rows and does no I/O.

A refusal is a fetch that ended with HTTP 403 (forbidden) or 429 (too many requests),
after the shared fetcher's own retries. After three refusals of a feed in a row, that
feed pauses: for 1 hour, then 2, then 4, and at most 6 hours while refusals continue.
The first successful fetch ends it.

Other failures neither count towards a pause nor reset the count:
  * network errors on our side (no Wi-Fi, DNS);
  * other HTTP errors, such as 404 or 500;
  * unusable bodies;
  * storage errors.
Only a successful fetch (ok or stale) resets it.

The pause is derived from the fetch log every time, so it needs no table of its own.
While a feed is paused no request is sent, so no fetch row is written.
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Mapping, Sequence

REFUSAL_HTTP_STATUSES = frozenset({403, 429})
COOLDOWN_AFTER = 3
COOLDOWN_STEPS = (timedelta(hours=1), timedelta(hours=2), timedelta(hours=4), timedelta(hours=6))


@dataclass(frozen=True)
class Cooldown:
    refusals: int                 # refusals in a row
    last_refusal_at: datetime
    until: datetime


def is_refusal(row: Mapping) -> bool:
    return (row["status"] == "error" and row["error_kind"] == "http"
            and row["http_status"] in REFUSAL_HTTP_STATUSES)


def refusal_streak(rows: Sequence[Mapping]) -> tuple[int, datetime | None]:
    """(refusals in a row, start time of the latest one) from finished fetch rows, newest first."""
    count, latest = 0, None
    for row in rows:
        if row["status"] in ("ok", "stale"):
            break
        if is_refusal(row):
            count += 1
            if latest is None:
                latest = datetime.fromisoformat(row["started_at"])
    return count, latest


def pause_length(refusals: int) -> timedelta:
    return COOLDOWN_STEPS[min(refusals - COOLDOWN_AFTER, len(COOLDOWN_STEPS) - 1)]


def cooldown(rows: Sequence[Mapping], now: datetime) -> Cooldown | None:
    """The active pause for a feed, or None if it may be fetched now."""
    count, latest = refusal_streak(rows)
    if count < COOLDOWN_AFTER or latest is None:
        return None
    until = latest + pause_length(count)
    return Cooldown(count, latest, until) if now < until else None
