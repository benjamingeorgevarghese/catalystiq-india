"""SQLite connection and schema.

Two tables:
  announcements - one row per unique announcement (UNIQUE dedup_key).
  fetch_log     - one row per feed fetch attempt, success or failure, so
                  outages and feed delays are visible later.
Columns that the feed may not supply are nullable: we store NULL rather
than a guess.
"""
import sqlite3
from pathlib import Path

SCHEMA = """
CREATE TABLE IF NOT EXISTS announcements (
    id                INTEGER PRIMARY KEY AUTOINCREMENT,
    dedup_key         TEXT NOT NULL UNIQUE,
    company_name      TEXT,
    symbol            TEXT,            -- NSE feeds do not provide it -> NULL
    category          TEXT,            -- from 'SUBJECT:' text only, else NULL
    description       TEXT,
    link              TEXT,
    published_at      TEXT,            -- ISO-8601 with +05:30, NULL if unparseable
    published_at_raw  TEXT,            -- exact string from the feed
    source_feed       TEXT NOT NULL,   -- first feed that delivered it
    fetched_at        TEXT NOT NULL,   -- UTC ISO-8601 when we first saw it
    raw_item          TEXT             -- original <item> XML for audit
);
CREATE INDEX IF NOT EXISTS idx_ann_published ON announcements(published_at);
CREATE INDEX IF NOT EXISTS idx_ann_company   ON announcements(company_name);

CREATE TABLE IF NOT EXISTS fetch_log (
    id               INTEGER PRIMARY KEY AUTOINCREMENT,
    feed_name        TEXT NOT NULL,
    url              TEXT NOT NULL,
    fetched_at       TEXT NOT NULL,
    status           TEXT NOT NULL,    -- ok | stale | error
    http_status      INTEGER,
    items_seen       INTEGER NOT NULL DEFAULT 0,
    items_new        INTEGER NOT NULL DEFAULT 0,
    items_rejected   INTEGER NOT NULL DEFAULT 0,
    feed_built_at    TEXT,             -- feed's own <lastBuildDate>
    error            TEXT
);
"""


def connect(path: str | Path) -> sqlite3.Connection:
    """Open (creating if needed) the database and ensure the schema exists."""
    if str(path) != ":memory:":
        Path(path).parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(path))
    conn.row_factory = sqlite3.Row
    init_schema(conn)
    return conn


def init_schema(conn: sqlite3.Connection) -> None:
    """Create tables/indexes if absent (idempotent)."""
    conn.executescript(SCHEMA)
    conn.commit()
