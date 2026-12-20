"""Plain data objects shared by the parser, collector and repository."""
from __future__ import annotations

import hashlib
import re
from dataclasses import dataclass, field
from datetime import date, datetime

# ---------------------------------------------------------------------------
# Deduplication identity - VERSIONED. Never edit algorithm 1 in place.
#
# Algorithm 1 (every announcement stored so far uses it):
#   parts = [ norm(title_raw).casefold(),       # the verbatim <title>
#             norm(published_at_raw),           # the verbatim pubDate string
#             norm(link),
#             norm(description) ]
#   key   = sha256( "\x1f".join(parts).encode("utf-8") ).hexdigest()
#   norm(x) = collapse all whitespace runs to one space, strip; None -> "".
# It deliberately EXCLUDES the feed name (a filing seen in two feeds is one
# announcement) and every derived field (company_name_clean, category,
# attributes, parsed timestamps), so parser upgrades can never change an
# existing identity. tests/test_dedup_algorithm.py pins golden vectors from real data.
#
# Algorithm 2 (corporate_action_content_v2, Corporate_action feed ONLY) lives in
# identity.py. DEDUP_ALGORITHM_VERSION below stays 1: it names algorithm 1, the
# default for every feed, and migration 0002 relies on it meaning exactly that.
# ---------------------------------------------------------------------------
DEDUP_ALGORITHM_VERSION = 1


def _norm(text: str | None) -> str:
    """Collapse whitespace so cosmetic differences don't defeat dedup."""
    return re.sub(r"\s+", " ", text or "").strip()


def compute_dedup_key(title_raw: str | None, published_at_raw: str | None,
                      link: str | None, description: str | None) -> str:
    """Dedup algorithm 1 (see module comment above)."""
    parts = [_norm(title_raw).casefold(), _norm(published_at_raw),
             _norm(link), _norm(description)]
    return hashlib.sha256("\x1f".join(parts).encode("utf-8")).hexdigest()


@dataclass(frozen=True)
class Announcement:
    """One announcement exactly as the feed reported it.

    Optional fields are None when the feed did not provide them. Nothing
    is inferred (in particular `feed_symbol` is never guessed from the name).

    Three groups, mirroring the database:
      verbatim source   : title_raw, description, link, published_at_raw,
                          raw_item, source_feed
      derived from it   : company_name_clean, category, attributes,
                          title_attributes, published_at (+precision/format),
                          feed_symbol
    """
    title_raw: str | None              # verbatim <title> (stored as title_raw)
    description: str | None
    link: str | None
    published_at: datetime | date | None   # tz-aware IST datetime, a date, or None
    published_at_raw: str | None           # untouched feed string
    source_feed: str
    published_precision: str | None = None  # 'second' | 'minute' | 'date' | None
    published_format: str | None = None     # which known format matched
    category: str | None = None
    company_name_clean: str | None = None   # title without appended '- Ex-Date: …'
    attributes: tuple = field(default_factory=tuple)        # ordered (key, value)
    title_attributes: tuple = field(default_factory=tuple)
    feed_symbol: str | None = None          # only if the feed itself states one
    raw_item: str | None = None

    # -- backward-compatible aliases (pre-Step-2 names) ---------------------
    @property
    def company_name(self) -> str | None:
        """Alias of title_raw (the verbatim title, NOT a cleaned name)."""
        return self.title_raw

    @property
    def symbol(self) -> str | None:
        """Alias of feed_symbol."""
        return self.feed_symbol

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
        """Stable identity under DEDUP_ALGORITHM_VERSION (feed excluded)."""
        return compute_dedup_key(self.title_raw, self.published_at_raw,
                                 self.link, self.description)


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
    # Step 2 additions (all optional; NULL in the database when unknown)
    error_kind: str | None = None    # network|http|size_limit|forbidden_xml|parse|storage
    bytes_compressed: int | None = None
    bytes_decoded: int | None = None
    duration_ms: int | None = None
    oldest_item_at: datetime | None = None
    newest_item_at: datetime | None = None
    items_without_timestamp: int | None = None
    # Phase B1: sightings that brought a raw form (e.g. a rebuilt pubDate) not seen before
    items_new_variants: int | None = None
