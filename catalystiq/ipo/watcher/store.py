"""All IPO-database writes the watcher makes. SQL lives here; decisions live elsewhere.

Inserts that may meet an existing row use `ON CONFLICT ... DO NOTHING`, never
`INSERT OR IGNORE`: OR IGNORE would also silently skip rows that break a CHECK
constraint, and bad data must fail loudly.
"""
from __future__ import annotations

import json
import sqlite3
from dataclasses import dataclass
from datetime import date, datetime, timezone

from catalystiq.ipo import config

from .classify import CLASSIFIER_VERSION, Classification, Flag
from .feed import ITEM_KEY_VERSION, FeedItem


def utc_iso(dt: datetime) -> str:
    """The one timestamp format stored in the IPO database (CHECK-enforced)."""
    if dt.tzinfo is None:
        raise ValueError("naive datetimes are not stored; pass an aware datetime")
    return dt.astimezone(timezone.utc).isoformat(timespec="microseconds")


def from_utc_iso(text: str) -> datetime:
    return datetime.fromisoformat(text)


def iso_date(d: date | None) -> str | None:
    return d.isoformat() if d else None


@dataclass
class FeedRunResult:
    feed: str
    url: str
    status: str = "error"                  # ok | stale | error | paused (paused: no request, nothing stored)
    http_status: int | None = None
    bytes_compressed: int | None = None
    bytes_decoded: int | None = None
    duration_ms: int | None = None
    feed_built_at: datetime | None = None
    feed_built_at_raw: str | None = None
    items_seen: int = 0
    items_new: int = 0
    items_malformed: int = 0
    ipo_items_new: int = 0
    events_new: int = 0
    oldest_item_date: date | None = None
    newest_item_date: date | None = None
    overlap_with_previous: int | None = None
    gap_suspected: bool | None = None
    error_kind: str | None = None
    error: str | None = None
    paused_until: datetime | None = None


class IpoRepository:
    def __init__(self, conn: sqlite3.Connection):
        self.conn = conn

    def commit(self) -> None:
        self.conn.commit()

    def rollback(self) -> None:
        self.conn.rollback()

    # ------------------------------------------------------------------ fetch log
    def close_abandoned_fetches(self, now: datetime) -> int:
        """Finish fetch rows left 'running' by a run that died. Call only while holding the run lock."""
        cur = self.conn.execute(
            "UPDATE ipo_fetch_log SET status='error', error_kind='abandoned', "
            "error='the run ended before this fetch finished', finished_at=? WHERE status='running'",
            (utc_iso(now),))
        return cur.rowcount

    def begin_fetch(self, feed: str, url: str, now: datetime) -> int:
        cur = self.conn.execute(
            "INSERT INTO ipo_fetch_log (feed, url, watcher_version, started_at, status) VALUES (?,?,?,?,'running')",
            (feed, url, config.WATCHER_VERSION, utc_iso(now)))
        return cur.lastrowid

    def finish_fetch(self, fetch_id: int, r: FeedRunResult, now: datetime) -> None:
        cur = self.conn.execute(
            """UPDATE ipo_fetch_log SET finished_at=?, status=?, http_status=?, bytes_compressed=?,
                 bytes_decoded=?, duration_ms=?, feed_built_at=?, feed_built_at_raw=?, items_seen=?,
                 items_new=?, items_malformed=?, oldest_item_date=?, newest_item_date=?,
                 overlap_with_previous=?, gap_suspected=?, error_kind=?, error=?
               WHERE id=? AND status='running'""",
            (utc_iso(now), r.status, r.http_status, r.bytes_compressed, r.bytes_decoded, r.duration_ms,
             utc_iso(r.feed_built_at) if r.feed_built_at else None, r.feed_built_at_raw, r.items_seen,
             r.items_new, r.items_malformed, iso_date(r.oldest_item_date), iso_date(r.newest_item_date),
             r.overlap_with_previous, None if r.gap_suspected is None else int(r.gap_suspected),
             r.error_kind, r.error, fetch_id))
        if cur.rowcount != 1:
            raise RuntimeError(f"fetch {fetch_id} was not running")

    def previous_successful_fetch(self, feed: str, before_id: int) -> sqlite3.Row | None:
        return self.conn.execute(
            "SELECT id, started_at FROM ipo_fetch_log WHERE feed=? AND id<? AND status IN ('ok','stale') "
            "ORDER BY id DESC LIMIT 1", (feed, before_id)).fetchone()

    def well_formed_item_ids_in_fetch(self, fetch_id: int) -> set[int]:
        """Items this fetch saw whose latest classification is not 'malformed' (for the gap check)."""
        return {r[0] for r in self.conn.execute(
            """SELECT DISTINCT s.item_id FROM ipo_item_sightings s
               JOIN ipo_item_classifications c ON c.item_id = s.item_id
               WHERE s.fetch_id = ? AND c.relevance <> 'malformed' AND c.classifier_version =
                     (SELECT MAX(classifier_version) FROM ipo_item_classifications WHERE item_id = s.item_id)""",
            (fetch_id,))}

    def recent_fetches(self, feed: str, limit: int = 200) -> list[sqlite3.Row]:
        """Finished fetches of a feed, newest first (read-only; also used by the health report)."""
        return self.conn.execute(
            "SELECT * FROM ipo_fetch_log WHERE feed=? AND status <> 'running' ORDER BY id DESC LIMIT ?",
            (feed, limit)).fetchall()

    def relevance_counts_in_fetch(self, fetch_id: int) -> dict[str, int]:
        """Items in this fetch by their latest classification."""
        rows = self.conn.execute(
            """SELECT c.relevance, count(*) FROM ipo_item_sightings s
               JOIN ipo_item_classifications c ON c.item_id = s.item_id
               WHERE s.fetch_id = ? AND c.classifier_version =
                     (SELECT MAX(classifier_version) FROM ipo_item_classifications WHERE item_id = s.item_id)
               GROUP BY c.relevance""", (fetch_id,))
        return {r[0]: r[1] for r in rows}

    # ------------------------------------------------------------------ evidence
    def record_item(self, feed: str, item: FeedItem, fetch_id: int, now: datetime) -> tuple[int, bool]:
        """Store the item if it is new; always record that this fetch saw it. Returns (item_id, is_new)."""
        cur = self.conn.execute(
            """INSERT INTO ipo_feed_items (feed, item_key, item_key_version, raw_item, title_raw, link,
                 description_raw, pub_date_raw, first_seen_at, first_seen_fetch_id)
               VALUES (?,?,?,?,?,?,?,?,?,?) ON CONFLICT (feed, item_key) DO NOTHING""",
            (feed, item.item_key, ITEM_KEY_VERSION, item.raw_item, item.title, item.link,
             item.description, item.pub_date_raw, utc_iso(now), fetch_id))
        is_new = cur.rowcount == 1
        item_id = self.conn.execute("SELECT id FROM ipo_feed_items WHERE feed=? AND item_key=?",
                                    (feed, item.item_key)).fetchone()[0]
        self.conn.execute("INSERT INTO ipo_item_sightings (fetch_id, position, item_id) VALUES (?,?,?)",
                          (fetch_id, item.position, item_id))
        return item_id, is_new

    # ------------------------------------------------------------------ derived
    def add_classification(self, item_id: int, c: Classification, now: datetime) -> int:
        cur = self.conn.execute(
            """INSERT INTO ipo_item_classifications (item_id, classifier_version, classified_at, relevance,
                 doc_type_raw, doc_type, circular_kind, board, company_name, name_key, isin, pub_date,
                 reasons_json) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)""",
            (item_id, CLASSIFIER_VERSION, utc_iso(now), c.relevance, c.doc_type_raw, c.doc_type,
             c.circular_kind, c.board, c.company_name, c.name_key, c.isin, iso_date(c.pub_date),
             json.dumps(list(c.reasons))))
        return cur.lastrowid

    def add_flag(self, flag: Flag, now: datetime, *, item_id: int | None = None, fetch_id: int | None = None,
                 issuer_id: int | None = None) -> int:
        cur = self.conn.execute(
            """INSERT INTO ipo_quality_flags (flag, severity, item_id, fetch_id, issuer_id, detail_json,
                 detector_version, flagged_at) VALUES (?,?,?,?,?,?,?,?)""",
            (flag.flag, flag.severity, item_id, fetch_id, issuer_id,
             json.dumps(flag.detail, ensure_ascii=False, default=str), CLASSIFIER_VERSION, utc_iso(now)))
        return cur.lastrowid

    # ------------------------------------------------------------------ issuers and issues
    def issuer_by_isin(self, isin: str) -> sqlite3.Row | None:
        return self.conn.execute("SELECT * FROM ipo_issuers WHERE isin=?", (isin,)).fetchone()

    def issuer_by_name_key(self, key: str) -> sqlite3.Row | None:
        return self.conn.execute("SELECT * FROM ipo_issuers WHERE name_key=?", (key,)).fetchone()

    def issuers_by_loose_key(self, loose: str, *, exclude_id: int) -> list[sqlite3.Row]:
        return self.conn.execute("SELECT * FROM ipo_issuers WHERE loose_key=? AND id<>? ORDER BY id",
                                 (loose, exclude_id)).fetchall()

    def create_issuer(self, key: str, loose: str, display_name: str, isin: str | None, item_id: int,
                      now: datetime) -> int:
        cur = self.conn.execute(
            "INSERT INTO ipo_issuers (name_key, loose_key, display_name, isin, first_seen_at, first_seen_item_id) "
            "VALUES (?,?,?,?,?,?)", (key, loose, display_name, isin, utc_iso(now), item_id))
        return cur.lastrowid

    def set_issuer_isin(self, issuer_id: int, isin: str) -> None:
        self.conn.execute("UPDATE ipo_issuers SET isin=? WHERE id=? AND isin IS NULL", (isin, issuer_id))

    def latest_issue(self, issuer_id: int) -> sqlite3.Row | None:
        return self.conn.execute("SELECT * FROM ipo_issues WHERE issuer_id=? ORDER BY id DESC LIMIT 1",
                                 (issuer_id,)).fetchone()

    def issue_dates(self, issue_id: int) -> tuple[date, list[date]]:
        """(first evidence date, listing-circular dates) for an issue. Dates are IST calendar dates."""
        created = self.conn.execute("SELECT created_at FROM ipo_issues WHERE id=?", (issue_id,)).fetchone()[0]
        first_event = self.conn.execute("SELECT MIN(event_date) FROM ipo_events WHERE issue_id=?",
                                        (issue_id,)).fetchone()[0]
        first = (date.fromisoformat(first_event) if first_event else
                 from_utc_iso(created).astimezone(config.EXCHANGE_TZ).date())
        listings = [date.fromisoformat(r[0]) for r in self.conn.execute(
            "SELECT event_date FROM ipo_events WHERE issue_id=? AND event_type='listing_circular' "
            "AND event_date IS NOT NULL", (issue_id,))]
        return first, listings

    def create_issue(self, issuer_id: int, item_id: int, now: datetime) -> int:
        cur = self.conn.execute("INSERT INTO ipo_issues (issuer_id, first_evidence_item_id, created_at) "
                                "VALUES (?,?,?)", (issuer_id, item_id, utc_iso(now)))
        return cur.lastrowid

    # ------------------------------------------------------------------ events and documents
    def event_exists(self, event_type: str, link: str) -> bool:
        return self.conn.execute("SELECT 1 FROM ipo_events WHERE event_type=? AND link=?",
                                 (event_type, link)).fetchone() is not None

    def add_event(self, *, issuer_id: int, issue_id: int | None, event_type: str, event_date: date | None,
                  link: str | None, item_id: int, classification_id: int, now: datetime) -> bool:
        cur = self.conn.execute(
            """INSERT INTO ipo_events (issuer_id, issue_id, event_type, event_date, link, source_item_id,
                 classification_id, detected_at) VALUES (?,?,?,?,?,?,?,?) ON CONFLICT DO NOTHING""",
            (issuer_id, issue_id, event_type, iso_date(event_date), link, item_id, classification_id,
             utc_iso(now)))
        return cur.rowcount == 1

    def register_document(self, *, url: str, doc_type: str, issuer_id: int, issue_id: int | None,
                          item_id: int, now: datetime) -> bool:
        cur = self.conn.execute(
            """INSERT INTO ipo_documents (url, doc_type, issuer_id, issue_id, source_item_id, registered_at)
               VALUES (?,?,?,?,?,?) ON CONFLICT (url) DO NOTHING""",
            (url, doc_type, issuer_id, issue_id, item_id, utc_iso(now)))
        return cur.rowcount == 1
