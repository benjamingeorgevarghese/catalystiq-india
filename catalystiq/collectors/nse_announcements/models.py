"""Plain data objects shared by the parser, collector and repository."""
from __future__ import annotations

import hashlib
import re
from dataclasses import dataclass, field
from datetime import date, datetime


def _norm(text: str | None) -> str:
    """Collapse whitespace so cosmetic differences don't defeat dedup."""
    return re.sub(r"\s+", " ", text or "").strip()


@dataclass(frozen=True)
class Announcement:
    """One announcement exactly as the feed reported it.

    Optional fields are None when the feed did not provide them. Nothing
    is inferred (in particular `symbol` is never guessed from the name).
    """
    company_name: str | None
    description: str | None
    link: str | None
    published_at: datetime | date | None   # tz-aware IST datetime, a date, or None
    published_at_raw: str | None           # untouched feed string
    source_feed: str
    published_precision: str | None = None  # 'second' | 'minute' | 'date' | None
    category: str | None = None
    symbol: str | None = None
    raw_item: str | None = None

    @property
    def published_at_iso(self) -> str | None:
        """ISO-8601 at exactly the precision the source gave.

        second -> 2026-11-23T10:47:09+05:30
        minute -> 2026-11-20T18:34+05:30   (no invented ':00')
        date   -> 2026-11-20               (no invented time)
        """
        v = self.published_at
        if v is None:
            return None
        if not isinstance(v, datetime):
            return v.isoformat()
        spec = "minutes" if self.published_precision == "minute" else "seconds"
        return v.isoformat(timespec=spec)

    @property
    def dedup_key(self) -> str:
        """Stable identity: sha256 of company + raw timestamp + link + text.

        The feed name is deliberately excluded so the same filing seen in
        both 'Online_announcements' and 'Financial_Results' is stored once.
        """
        parts = [
            _norm(self.company_name).casefold(),
            _norm(self.published_at_raw),
            _norm(self.link),
            _norm(self.description),
        ]
        return hashlib.sha256("\x1f".join(parts).encode("utf-8")).hexdigest()


@dataclass
class ParsedFeed:
    """Result of parsing one feed document."""
    items: list[Announcement] = field(default_factory=list)
    rejected: list[str] = field(default_factory=list)   # reasons, one per bad item
    last_build_date: datetime | None = None


@dataclass
class FeedResult:
    """Outcome of collecting one feed (also what gets logged)."""
    feed_name: str
    url: str
    status: str                  # ok | stale | error
    http_status: int | None = None
    items_seen: int = 0
    items_new: int = 0
    items_rejected: int = 0
    feed_built_at: datetime | None = None
    error: str | None = None
