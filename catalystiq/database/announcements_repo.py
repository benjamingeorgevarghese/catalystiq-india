"""All SQL for announcements, provenance, quality flags and the fetch log.

Ownership: this repository (used by the collector) writes ONLY observation and
source columns. It never writes `announcement_processing` - that table belongs
to the future intelligence module, so `processed_at` can never be confused with
`published_at` or `first_seen_at`.
"""
from __future__ import annotations

import hashlib
import json
import sqlite3
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import TYPE_CHECKING, Iterable

if TYPE_CHECKING:  # type hints only; avoids a circular import with the collector
    from catalystiq.collectors.nse_announcements.models import Announcement, FeedResult
    from catalystiq.collectors.nse_announcements.quality import QualityFlag

PARSER_VERSION_DEFAULT = 2
DETECTOR_VERSION_DEFAULT = 1


def _ts(dt: datetime) -> str:
    """UTC timestamps are always written with microseconds so they sort as text."""
    return dt.astimezone(timezone.utc).isoformat(timespec="microseconds")


def _opt_iso(dt: datetime | None) -> str | None:
    return dt.isoformat() if dt else None


@dataclass(frozen=True)
class Sighting:
    announcement_id: int
    is_new: bool          # False = duplicate of an announcement we already hold
    new_variant: bool = False          # True = a raw form (e.g. a new pubDate) not seen before in this feed
    namespace: str = "nse_item_v1"     # identity namespace that matched (or created) the announcement


@dataclass(frozen=True)
class FeedPolicy:
    feed_name: str
    dedup_algorithm: int               # 1 or 2
    namespace: str                     # nse_item_v1 | corporate_action_content_v2
    pubdate_semantics: str             # announcement_publication | feed_generation | unknown
    policy_id: int | None              # None = no recorded policy (the default: algorithm 1, unknown)


DEFAULT_NAMESPACE = "nse_item_v1"


class AnnouncementRepository:
    def __init__(self, conn: sqlite3.Connection):
        self.conn = conn

    # -- fetch log ---------------------------------------------------------
    def begin_fetch(self, feed_name: str, url: str, started_at: datetime) -> int:
        """Record that an attempt started (status 'running'); returns fetch_log.id.

        If the process dies mid-run the row stays 'running' - visible evidence.
        """
        cur = self.conn.execute(
            "INSERT INTO fetch_log (feed_name, url, fetched_at, status) VALUES (?,?,?, 'running')",
            (feed_name, url, _ts(started_at)))
        return cur.lastrowid

    def finish_fetch(self, fetch_id: int, r: "FeedResult", parser_version: int = PARSER_VERSION_DEFAULT) -> None:
        self.conn.execute(
            """UPDATE fetch_log SET status=?, http_status=?, items_seen=?, items_new=?, items_rejected=?,
                      feed_built_at=?, error=?, error_kind=?, bytes_compressed=?, bytes_decoded=?,
                      duration_ms=?, oldest_item_at=?, newest_item_at=?, items_without_timestamp=?,
                      parser_version=?, items_new_variants=? WHERE id=?""",
            (r.status, r.http_status, r.items_seen, r.items_new, r.items_rejected,
             _opt_iso(r.feed_built_at), r.error, r.error_kind, r.bytes_compressed, r.bytes_decoded,
             r.duration_ms, _opt_iso(r.oldest_item_at), _opt_iso(r.newest_item_at),
             r.items_without_timestamp, parser_version, r.items_new_variants, fetch_id))

    def log_fetch(self, r: "FeedResult", fetched_at: datetime | None = None) -> int:
        """One-shot logging of a finished fetch (kept for callers that don't stream)."""
        fid = self.begin_fetch(r.feed_name, r.url, fetched_at or datetime.now(timezone.utc))
        self.finish_fetch(fid, r)
        return fid

    # -- feed policy -----------------------------------------------------------
    def policy_for(self, feed_name: str) -> FeedPolicy:
        """The current identity/timestamp policy for a feed (default: algorithm 1, unknown)."""
        row = self.conn.execute(
            "SELECT id, dedup_algorithm, identity_namespace, pubdate_semantics FROM feed_policies "
            "WHERE feed_name=? AND superseded_at IS NULL", (feed_name,)).fetchone()
        if row is None:
            return FeedPolicy(feed_name, 1, DEFAULT_NAMESPACE, "unknown", None)
        return FeedPolicy(feed_name, row[1], row[2], row[3], row[0])

    def _owner(self, namespace: str, key: str) -> int | None:
        row = self.conn.execute("SELECT announcement_id FROM announcement_identity_keys "
                                "WHERE namespace=? AND key=?", (namespace, key)).fetchone()
        return row[0] if row else None

    def _register_key(self, namespace: str, key: str, ann_id: int, seen: str, fetch_id: int | None) -> None:
        self.conn.execute(
            "INSERT INTO announcement_identity_keys (namespace, key, announcement_id, registered_at, "
            "registered_by, fetch_id) VALUES (?,?,?,?,'collector',?) ON CONFLICT(namespace, key) DO NOTHING",
            (namespace, key, ann_id, seen, fetch_id))

    # -- announcements -----------------------------------------------------
    def record_sighting(self, a: "Announcement", *, fetch_id: int | None, seen_at: datetime,
                        flags: Iterable["QualityFlag"] = (),
                        parser_version: int = PARSER_VERSION_DEFAULT,
                        detector_version: int = DETECTOR_VERSION_DEFAULT) -> Sighting:
        """Store a new announcement OR record that a known one was seen again.

        Identity (see collectors/nse_announcements/identity.py):
          1. the exact form's algorithm-1 key (nse_item_v1) is looked up first - an
             exact form we already hold always maps to the row that holds it;
          2. only for a feed whose recorded policy is algorithm 2 (Corporate_action
             only) and only for an eligible item, the corporate_action_content_v2
             key is looked up next - a rebuild with a new pubDate routes to the
             existing owner and NO new announcement row is created;
          3. otherwise a new announcement is stored.
        Every sighting refreshes provenance (announcement_sources) and the raw form
        it arrived in (announcement_variants: one row per distinct raw form per
        feed, so every pubDate ever observed is kept).
        """
        from catalystiq.collectors.nse_announcements.identity import NAMESPACE_V1, NAMESPACE_V2, algorithm2_for
        from catalystiq.collectors.nse_announcements.quality import QualityFlag
        seen = _ts(seen_at)
        policy = self.policy_for(a.source_feed)
        k1, k2 = a.dedup_key, None
        flags = list(flags)
        if policy.dedup_algorithm == 2:
            decision = algorithm2_for(a.source_feed, a.title_raw, a.link, a.description, a.raw_item)
            k2 = decision.key
            if k2 is None:
                flags.append(QualityFlag("identity_algorithm2_ineligible", "warning", {
                    "reason": decision.reason, "identified_by": NAMESPACE_V1,
                    "note": "stored as a separate record under algorithm 1; review before treating as a repeat"}))

        ann_id, namespace = self._owner(NAMESPACE_V1, k1), NAMESPACE_V1
        if ann_id is None and k2 is not None:
            ann_id, namespace = self._owner(NAMESPACE_V2, k2), NAMESPACE_V2

        is_new = ann_id is None
        if is_new:
            key, version, namespace = (k2, 2, NAMESPACE_V2) if k2 is not None else (k1, 1, NAMESPACE_V1)
            if k2 is None:
                flags += self._content_repeat_flags(a, QualityFlag)
            cur = self.conn.execute(       # plain INSERT: a dedup_key clash here means the key index is wrong
                """INSERT INTO announcements
                   (dedup_key, dedup_version, title_raw, description, link, published_at_raw, raw_item,
                    source_feed, company_name_clean, category, attributes_json, title_attributes_json,
                    published_at, published_precision, published_format, feed_symbol, parser_version,
                    first_seen_at, last_seen_at, first_seen_fetch_id)
                   VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                (key, version, a.title_raw, a.description, a.link, a.published_at_raw,
                 a.raw_item, a.source_feed, a.company_name_clean, a.category,
                 json.dumps([list(p) for p in a.attributes], ensure_ascii=False),
                 json.dumps([list(p) for p in a.title_attributes], ensure_ascii=False),
                 a.published_at_iso, a.published_precision, a.published_format, a.feed_symbol,
                 parser_version, seen, seen, fetch_id))
            ann_id = cur.lastrowid
            if k2 is not None:
                self._register_key(NAMESPACE_V2, k2, ann_id, seen, fetch_id)
            for f in flags:
                self.conn.execute(
                    """INSERT INTO announcement_quality_flags
                       (announcement_id, flag, severity, detail_json, detector_version, detected_at)
                       VALUES (?,?,?,?,?,?) ON CONFLICT DO NOTHING""",
                    (ann_id, f.flag, f.severity,
                     json.dumps(f.detail, ensure_ascii=False) if f.detail else None,
                     detector_version, seen))
        else:
            self.conn.execute("UPDATE announcements SET last_seen_at=? WHERE id=? AND last_seen_at < ?",
                              (seen, ann_id, seen))
        # every exact form ever seen resolves to its row through its algorithm-1 key
        self._register_key(NAMESPACE_V1, k1, ann_id, seen, fetch_id)
        self.conn.execute(
            """INSERT INTO announcement_sources
               (announcement_id, feed_name, first_seen_at, last_seen_at, first_seen_fetch_id, last_seen_fetch_id)
               VALUES (?,?,?,?,?,?)
               ON CONFLICT(announcement_id, feed_name) DO UPDATE SET
                 last_seen_at=excluded.last_seen_at, last_seen_fetch_id=excluded.last_seen_fetch_id
                 WHERE excluded.last_seen_at >= announcement_sources.last_seen_at""",
            (ann_id, a.source_feed, seen, seen, fetch_id, fetch_id))
        new_variant = self._record_variant(a, ann_id, k1, policy, seen, fetch_id)
        return Sighting(ann_id, is_new, new_variant, namespace)

    def _record_variant(self, a: "Announcement", ann_id: int, k1: str, policy: FeedPolicy,
                        seen: str, fetch_id: int | None) -> bool:
        raw = a.raw_item or ""
        sha = hashlib.sha256(raw.encode("utf-8")).hexdigest()
        exists = self.conn.execute(
            "SELECT 1 FROM announcement_variants WHERE announcement_id=? AND feed_name=? AND raw_item_sha256=?",
            (ann_id, a.source_feed, sha)).fetchone() is not None
        self.conn.execute(
            """INSERT INTO announcement_variants (announcement_id, feed_name, raw_item, raw_item_sha256,
                   published_at_raw, item_key_v1, pubdate_semantics, semantics_policy_id,
                   first_seen_at, last_seen_at, first_seen_fetch_id, last_seen_fetch_id)
               VALUES (?,?,?,?,?,?,?,?,?,?,?,?)
               ON CONFLICT(announcement_id, feed_name, raw_item_sha256) DO UPDATE SET
                 last_seen_at=excluded.last_seen_at, last_seen_fetch_id=excluded.last_seen_fetch_id
                 WHERE excluded.last_seen_at >= announcement_variants.last_seen_at""",
            (ann_id, a.source_feed, raw, sha, a.published_at_raw, k1, policy.pubdate_semantics,
             policy.policy_id, seen, seen, fetch_id, fetch_id))
        return not exists

    def _content_repeat_flags(self, a: "Announcement", QualityFlag) -> list:
        """Evidence for timestamp volatility in an algorithm-1 feed. Never changes identity."""
        row = self.conn.execute(
            "SELECT id, published_at_raw FROM announcements WHERE source_feed=? AND company_name_clean IS ? "
            "AND title_raw IS ? AND link IS ? AND description IS ? ORDER BY id LIMIT 1",
            (a.source_feed, a.company_name_clean, a.title_raw, a.link, a.description)).fetchone()
        if row is None:
            return []
        return [QualityFlag("content_repeat_new_pubdate", "warning", {
            "prior_announcement_id": row[0], "prior_published_at_raw": row[1],
            "published_at_raw": a.published_at_raw,
            "note": ("same title/link/description already stored in this feed with a different pubDate; "
                     "stored as a separate record under algorithm 1. Evidence only: no identity rule changed.")})]

    def insert_if_new(self, a: "Announcement", fetched_at: datetime | None = None) -> bool:
        """Compatibility wrapper: True if the announcement was new."""
        return self.record_sighting(a, fetch_id=None,
                                    seen_at=fetched_at or datetime.now(timezone.utc)).is_new

    # -- transaction control -------------------------------------------------
    def commit(self) -> None:
        self.conn.commit()

    def rollback(self) -> None:
        self.conn.rollback()

    def count(self) -> int:
        return self.conn.execute("SELECT COUNT(*) FROM announcements").fetchone()[0]
