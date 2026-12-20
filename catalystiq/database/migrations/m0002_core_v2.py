"""0002 - core v2 (Step 2).

Rebuilds `announcements` with three clearly separated column groups, adds
provenance, quality flags and append-only processing history, extends
`fetch_log`, and installs ownership triggers.

Every existing row is carried over with its id, dedup_key and all verbatim
fields unchanged; `fetched_at` becomes `first_seen_at` (same value, same
meaning). Derived columns are re-derived from the stored raw XML and each is
cross-checked against what was stored - if the parser cannot reproduce history
the migration aborts and rolls back.

Module-level step functions are called through module globals so tests can
inject a failure at a precise point.
"""
from __future__ import annotations

import json
import sqlite3
from datetime import datetime, timezone

CREATE_ANNOUNCEMENTS_V2 = """
CREATE TABLE announcements_new (
  id                    INTEGER PRIMARY KEY,
  dedup_key             TEXT NOT NULL UNIQUE,
  dedup_version         INTEGER NOT NULL CHECK (dedup_version >= 1),
  -- (1) VERBATIM SOURCE - immutable
  title_raw             TEXT,
  description           TEXT,
  link                  TEXT,
  published_at_raw      TEXT,
  raw_item              TEXT NOT NULL,
  source_feed           TEXT NOT NULL,
  -- (2) DERIVED FROM SOURCE - re-derivable from raw_item
  company_name_clean    TEXT,
  category              TEXT,
  attributes_json       TEXT CHECK (attributes_json IS NULL OR json_valid(attributes_json)),
  title_attributes_json TEXT CHECK (title_attributes_json IS NULL OR json_valid(title_attributes_json)),
  published_at          TEXT,
  published_precision   TEXT CHECK (published_precision IN ('second','minute','date')),
  published_format      TEXT,
  feed_symbol           TEXT,
  parser_version        INTEGER NOT NULL,
  -- (3) COLLECTOR OBSERVATION (UTC)
  first_seen_at         TEXT NOT NULL,
  last_seen_at          TEXT NOT NULL,
  first_seen_fetch_id   INTEGER REFERENCES fetch_log(id),
  CHECK ((published_at IS NULL) = (published_precision IS NULL))
)"""

FETCH_LOG_NEW_COLUMNS = [
    ("error_kind", "TEXT"), ("bytes_compressed", "INTEGER"), ("bytes_decoded", "INTEGER"),
    ("duration_ms", "INTEGER"), ("oldest_item_at", "TEXT"), ("newest_item_at", "TEXT"),
    ("items_without_timestamp", "INTEGER"), ("parser_version", "INTEGER"),
]

INDEXES = [
    "CREATE INDEX idx_ann_published ON announcements(published_at)",
    "CREATE INDEX idx_ann_company   ON announcements(company_name_clean)",
    "CREATE INDEX idx_ann_feed_seen ON announcements(source_feed, first_seen_at)",
]

SOURCES_DDL = """
CREATE TABLE announcement_sources (
  announcement_id       INTEGER NOT NULL REFERENCES announcements(id),
  feed_name             TEXT NOT NULL,
  first_seen_at         TEXT NOT NULL,
  last_seen_at          TEXT NOT NULL,
  first_seen_fetch_id   INTEGER REFERENCES fetch_log(id),
  last_seen_fetch_id    INTEGER REFERENCES fetch_log(id),
  PRIMARY KEY (announcement_id, feed_name)
)"""

FLAGS_DDL = """
CREATE TABLE announcement_quality_flags (
  id               INTEGER PRIMARY KEY,
  announcement_id  INTEGER NOT NULL REFERENCES announcements(id),
  flag             TEXT NOT NULL,
  severity         TEXT NOT NULL CHECK (severity IN ('info','warning','error')),
  detail_json      TEXT CHECK (detail_json IS NULL OR json_valid(detail_json)),
  detector_version INTEGER NOT NULL,
  detected_at      TEXT NOT NULL,
  UNIQUE (announcement_id, flag, detector_version)
)"""

PROCESSING_DDL = """
CREATE TABLE announcement_processing (
  id                INTEGER PRIMARY KEY,
  announcement_id   INTEGER NOT NULL REFERENCES announcements(id),
  stage             TEXT NOT NULL,
  processor_version TEXT NOT NULL,
  attempt_no        INTEGER NOT NULL CHECK (attempt_no >= 1),
  status            TEXT NOT NULL CHECK (status IN ('started','succeeded','failed','skipped')),
  started_at        TEXT NOT NULL,
  processed_at      TEXT,
  error             TEXT,
  output_json       TEXT CHECK (output_json IS NULL OR json_valid(output_json)),
  UNIQUE (announcement_id, stage, processor_version, attempt_no)
)"""

TRIGGERS = [
    # Original evidence is immutable; derived columns and last_seen_at stay updatable.
    """CREATE TRIGGER trg_ann_source_immutable
       BEFORE UPDATE OF id, dedup_key, dedup_version, title_raw, description, link,
                        published_at_raw, raw_item, source_feed, first_seen_at,
                        first_seen_fetch_id ON announcements
       BEGIN SELECT RAISE(ABORT, 'announcements: source/observation fields are immutable'); END""",
    """CREATE TRIGGER trg_ann_no_delete BEFORE DELETE ON announcements
       BEGIN SELECT RAISE(ABORT, 'announcements: rows may not be deleted'); END""",
    # Processing history is append-only: finished attempts are frozen, none deleted.
    """CREATE TRIGGER trg_proc_identity_immutable
       BEFORE UPDATE OF announcement_id, stage, processor_version, attempt_no, started_at
       ON announcement_processing
       BEGIN SELECT RAISE(ABORT, 'announcement_processing: identity fields are immutable'); END""",
    """CREATE TRIGGER trg_proc_final_frozen
       BEFORE UPDATE ON announcement_processing WHEN OLD.status <> 'started'
       BEGIN SELECT RAISE(ABORT, 'announcement_processing: a finished attempt cannot be modified'); END""",
    """CREATE TRIGGER trg_proc_no_delete BEFORE DELETE ON announcement_processing
       BEGIN SELECT RAISE(ABORT, 'announcement_processing: attempts may not be deleted'); END""",
]

# Verbatim old column -> new column (used by the copy and by verification).
VERBATIM_MAP = [("company_name", "title_raw"), ("description", "description"), ("link", "link"),
                ("published_at_raw", "published_at_raw"), ("raw_item", "raw_item"),
                ("source_feed", "source_feed"), ("dedup_key", "dedup_key"),
                ("fetched_at", "first_seen_at"), ("symbol", "feed_symbol"),
                ("category", "category"), ("published_at", "published_at")]


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="microseconds")


def extend_fetch_log(conn) -> None:
    for col, typ in FETCH_LOG_NEW_COLUMNS:
        conn.execute(f"ALTER TABLE fetch_log ADD COLUMN {col} {typ}")


def rebuild_announcements(conn) -> None:
    """Create announcements_new and copy every row, re-deriving derived columns."""
    from catalystiq.collectors.nse_announcements.models import DEDUP_ALGORITHM_VERSION, compute_dedup_key
    from catalystiq.collectors.nse_announcements.parser import PARSER_VERSION, parse_feed

    conn.execute(CREATE_ANNOUNCEMENTS_V2)
    conn.row_factory = sqlite3.Row
    try:
        fetch_ids: dict[tuple, list[int]] = {}
        for r in conn.execute("SELECT id, feed_name, fetched_at FROM fetch_log"):
            fetch_ids.setdefault((r["feed_name"], r["fetched_at"]), []).append(r["id"])

        for old in conn.execute("SELECT * FROM announcements ORDER BY id").fetchall():
            if old["raw_item"] is None:
                raise RuntimeError(f"announcement id={old['id']} has no raw_item; cannot migrate losslessly")
            parsed = parse_feed("<rss><channel>" + old["raw_item"] + "</channel></rss>", old["source_feed"])
            if len(parsed.items) != 1:
                raise RuntimeError(f"announcement id={old['id']}: raw_item did not re-parse to one item")
            a = parsed.items[0]

            # The parser must reproduce what was stored; otherwise history is not understood.
            expected = {"company_name": a.title_raw, "description": a.description, "link": a.link,
                        "published_at_raw": a.published_at_raw, "published_at": a.published_at_iso,
                        "category": a.category}
            for col, value in expected.items():
                if old[col] != value:
                    raise RuntimeError(f"announcement id={old['id']}: re-derived {col}={value!r} "
                                       f"differs from stored {old[col]!r}")
            if compute_dedup_key(old["company_name"], old["published_at_raw"], old["link"],
                                 old["description"]) != old["dedup_key"]:
                raise RuntimeError(f"announcement id={old['id']}: dedup_key not reproducible")

            matches = fetch_ids.get((old["source_feed"], old["fetched_at"]), [])
            first_fetch = matches[0] if len(matches) == 1 else None    # only an exact, unique match
            conn.execute(
                """INSERT INTO announcements_new
                   (id, dedup_key, dedup_version, title_raw, description, link, published_at_raw,
                    raw_item, source_feed, company_name_clean, category, attributes_json,
                    title_attributes_json, published_at, published_precision, published_format,
                    feed_symbol, parser_version, first_seen_at, last_seen_at, first_seen_fetch_id)
                   VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                (old["id"], old["dedup_key"], DEDUP_ALGORITHM_VERSION, old["company_name"],
                 old["description"], old["link"], old["published_at_raw"], old["raw_item"],
                 old["source_feed"], a.company_name_clean, old["category"],
                 json.dumps([list(p) for p in a.attributes], ensure_ascii=False),
                 json.dumps([list(p) for p in a.title_attributes], ensure_ascii=False),
                 old["published_at"], a.published_precision, a.published_format,
                 old["symbol"], PARSER_VERSION, old["fetched_at"], old["fetched_at"], first_fetch))
    finally:
        conn.row_factory = None
    conn.execute("DROP TABLE announcements")
    conn.execute("ALTER TABLE announcements_new RENAME TO announcements")
    for stmt in INDEXES:
        conn.execute(stmt)


def create_provenance_and_flags(conn) -> None:
    """announcement_sources + quality flags, backfilled only with verified facts."""
    from catalystiq.collectors.nse_announcements.parser import parse_feed
    from catalystiq.collectors.nse_announcements.quality import DETECTOR_VERSION, detect_flags

    conn.execute(SOURCES_DDL)
    conn.execute(FLAGS_DDL)
    detected_at = _now_iso()
    conn.row_factory = sqlite3.Row
    try:
        for r in conn.execute("SELECT * FROM announcements ORDER BY id").fetchall():
            # Provenance: the feed that first delivered it is the only verified association.
            conn.execute(
                "INSERT INTO announcement_sources VALUES (?,?,?,?,?,?)",
                (r["id"], r["source_feed"], r["first_seen_at"], r["last_seen_at"],
                 r["first_seen_fetch_id"], r["first_seen_fetch_id"]))
            conn.execute(
                "INSERT INTO announcement_quality_flags (announcement_id, flag, severity, detail_json,"
                " detector_version, detected_at) VALUES (?,?,?,?,?,?)",
                (r["id"], "last_seen_lower_bound", "info",
                 json.dumps({"note": "pre-v2 rows had no sighting history; last_seen_at was initialised "
                                     "from first_seen_at and is a lower bound, not a measurement"}),
                 DETECTOR_VERSION, detected_at))
            a = parse_feed("<rss><channel>" + r["raw_item"] + "</channel></rss>", r["source_feed"]).items[0]
            first_seen = datetime.fromisoformat(r["first_seen_at"])
            for f in detect_flags(a, first_seen):
                conn.execute(
                    "INSERT INTO announcement_quality_flags (announcement_id, flag, severity, detail_json,"
                    " detector_version, detected_at) VALUES (?,?,?,?,?,?)",
                    (r["id"], f.flag, f.severity,
                     json.dumps(f.detail, ensure_ascii=False) if f.detail else None,
                     DETECTOR_VERSION, detected_at))
    finally:
        conn.row_factory = None


def create_processing_and_triggers(conn) -> None:
    conn.execute(PROCESSING_DDL)
    for stmt in TRIGGERS:
        conn.execute(stmt)


def up(conn) -> None:
    extend_fetch_log(conn)
    rebuild_announcements(conn)
    create_provenance_and_flags(conn)
    create_processing_and_triggers(conn)


class VerificationFailed(RuntimeError):
    pass


def _expect(label: str, got, want=0) -> tuple[str, str]:
    if got != want:
        raise VerificationFailed(f"{label}: expected {want}, got {got}")
    return (label, "ok" if want == 0 else f"ok ({got})")


def verify(conn, has_pre: bool) -> list[tuple[str, str]]:
    """Preservation checks; raising aborts and rolls back the migration."""
    from catalystiq.collectors.nse_announcements.models import compute_dedup_key

    q = lambda sql: conn.execute(sql).fetchone()[0]   # noqa: E731
    out = [
        _expect("announcement_sources: one row per announcement",
                q("SELECT count(*) FROM announcements a LEFT JOIN announcement_sources s "
                  "ON s.announcement_id=a.id AND s.feed_name=a.source_feed WHERE s.announcement_id IS NULL")),
        _expect("every announcement carries last_seen_lower_bound flag",
                q("SELECT count(*) FROM announcements a WHERE NOT EXISTS (SELECT 1 FROM "
                  "announcement_quality_flags f WHERE f.announcement_id=a.id AND f.flag='last_seen_lower_bound')")),
        _expect("published_at/precision pairing", q(
            "SELECT count(*) FROM announcements WHERE (published_at IS NULL) <> (published_precision IS NULL)")),
    ]
    bad = sum(1 for r in conn.execute("SELECT title_raw, published_at_raw, link, description, dedup_key "
                                      "FROM announcements") if compute_dedup_key(*r[:4]) != r[4])
    out.append(_expect("dedup_key recomputes from stored source fields (algorithm 1)", bad))
    if has_pre:
        out += [
            _expect("announcement count equals pre-migration",
                    q("SELECT count(*) FROM announcements"), q("SELECT count(*) FROM pre.announcements")),
            _expect("fetch_log count equals pre-migration",
                    q("SELECT count(*) FROM fetch_log"), q("SELECT count(*) FROM pre.fetch_log")),
            _expect("ids missing after migration", q(
                "SELECT count(*) FROM pre.announcements p LEFT JOIN announcements a ON a.id=p.id "
                "WHERE a.id IS NULL")),
        ]
        for old_col, new_col in VERBATIM_MAP:
            out.append(_expect(f"{old_col} -> {new_col} identical for every row", q(
                f"SELECT count(*) FROM pre.announcements p JOIN announcements a ON a.id=p.id "
                f"WHERE p.{old_col} IS NOT a.{new_col}")))
        cols = [r[1] for r in conn.execute("PRAGMA pre.table_info(fetch_log)")]
        diff = " OR ".join(f"p.{c} IS NOT f.{c}" for c in cols)
        out.append(_expect("fetch_log rows unchanged (all original columns)", q(
            f"SELECT count(*) FROM pre.fetch_log p JOIN fetch_log f ON f.id=p.id WHERE {diff}")))
    return out
