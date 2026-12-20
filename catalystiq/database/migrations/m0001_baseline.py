"""0001 - baseline: the exact schema shipped through Step 1.

Fresh database  -> creates it.
Existing v0 DB  -> verifies it matches this schema exactly, then simply
                   adopts it (no DDL); anything else is refused as "unmanaged".
"""
import sqlite3

BASELINE_STATEMENTS = [
    """CREATE TABLE announcements (
        id                INTEGER PRIMARY KEY AUTOINCREMENT,
        dedup_key         TEXT NOT NULL UNIQUE,
        company_name      TEXT,
        symbol            TEXT,
        category          TEXT,
        description       TEXT,
        link              TEXT,
        published_at      TEXT,
        published_at_raw  TEXT,
        source_feed       TEXT NOT NULL,
        fetched_at        TEXT NOT NULL,
        raw_item          TEXT
    )""",
    "CREATE INDEX idx_ann_published ON announcements(published_at)",
    "CREATE INDEX idx_ann_company   ON announcements(company_name)",
    """CREATE TABLE fetch_log (
        id               INTEGER PRIMARY KEY AUTOINCREMENT,
        feed_name        TEXT NOT NULL,
        url              TEXT NOT NULL,
        fetched_at       TEXT NOT NULL,
        status           TEXT NOT NULL,
        http_status      INTEGER,
        items_seen       INTEGER NOT NULL DEFAULT 0,
        items_new        INTEGER NOT NULL DEFAULT 0,
        items_rejected   INTEGER NOT NULL DEFAULT 0,
        feed_built_at    TEXT,
        error            TEXT
    )""",
]


def _user_tables(conn) -> list[str]:
    return [r[0] for r in conn.execute(
        "SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%' ORDER BY name")]


def structure(conn) -> dict:
    """Comparable description of tables, columns and indexes."""
    out = {}
    for t in _user_tables(conn):
        cols = [tuple(r[1:6]) for r in conn.execute(f"PRAGMA table_info({t})")]
        idx = sorted(r[1] for r in conn.execute(f"PRAGMA index_list({t})") if not r[1].startswith("sqlite_"))
        out[t] = (cols, idx)
    return out


def expected_structure() -> dict:
    mem = sqlite3.connect(":memory:")
    for stmt in BASELINE_STATEMENTS:
        mem.execute(stmt)
    result = structure(mem)
    mem.close()
    return result


def up(conn) -> None:
    # schema_migrations is the runner's own bookkeeping table, not data.
    if not [t for t in _user_tables(conn) if t != "schema_migrations"]:
        for stmt in BASELINE_STATEMENTS:
            conn.execute(stmt)
        return
    # Existing database: adopt only if it is exactly the known baseline
    # (a schema_migrations table, created by the runner this transaction, is ignored).
    got = {k: v for k, v in structure(conn).items() if k != "schema_migrations"}
    if got != expected_structure():
        raise RuntimeError("existing database does not match the known Step-1 baseline "
                           "schema; refusing to treat it as managed")


def verify(conn, has_pre: bool) -> list[tuple[str, str]]:
    return [("baseline schema present", "ok")]
