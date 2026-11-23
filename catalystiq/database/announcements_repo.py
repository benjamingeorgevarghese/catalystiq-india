"""All SQL for announcements and the fetch log lives here."""
from __future__ import annotations

import sqlite3
from datetime import datetime, timezone
from typing import TYPE_CHECKING

if TYPE_CHECKING:  # type hints only; avoids a circular import with the collector
    from catalystiq.collectors.nse_announcements.models import Announcement, FeedResult


def _iso(dt: datetime | None) -> str | None:
    return dt.isoformat() if dt else None


class AnnouncementRepository:
    def __init__(self, conn: sqlite3.Connection):
        self.conn = conn

    def insert_if_new(self, a: Announcement, fetched_at: datetime | None = None) -> bool:
        """Insert unless an announcement with the same dedup_key exists.

        Returns True if a new row was written, False if it was a duplicate.
        Duplicate detection is enforced by the UNIQUE constraint, so it is
        safe even if two collectors run concurrently.
        """
        fetched_at = fetched_at or datetime.now(timezone.utc)
        cur = self.conn.execute(
            """INSERT OR IGNORE INTO announcements
               (dedup_key, company_name, symbol, category, description, link,
                published_at, published_at_raw, source_feed, fetched_at, raw_item)
               VALUES (?,?,?,?,?,?,?,?,?,?,?)""",
            (a.dedup_key, a.company_name, a.symbol, a.category, a.description,
             a.link, a.published_at_iso, a.published_at_raw, a.source_feed,
             fetched_at.isoformat(), a.raw_item),
        )
        return cur.rowcount == 1

    def log_fetch(self, r: FeedResult, fetched_at: datetime | None = None) -> None:
        """Record one fetch attempt (success, stale or error)."""
        fetched_at = fetched_at or datetime.now(timezone.utc)
        self.conn.execute(
            """INSERT INTO fetch_log
               (feed_name, url, fetched_at, status, http_status, items_seen,
                items_new, items_rejected, feed_built_at, error)
               VALUES (?,?,?,?,?,?,?,?,?,?)""",
            (r.feed_name, r.url, fetched_at.isoformat(), r.status, r.http_status,
             r.items_seen, r.items_new, r.items_rejected, _iso(r.feed_built_at), r.error),
        )

    def commit(self) -> None:
        self.conn.commit()

    def count(self) -> int:
        return self.conn.execute("SELECT COUNT(*) FROM announcements").fetchone()[0]
