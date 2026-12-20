"""i0001: the IPO watcher schema (phase I1).

Creates the IPO database's tables:
  * the fetch log;
  * immutable feed evidence and its sightings;
  * versioned item classifications;
  * issuers, issues, events and the document registry;
  * owner-captured subscription snapshots;
  * quality flags.

It also marks the file as a CatalystIQ IPO database: the SQLite header's application_id
becomes 'IPO1'.

Ownership rules, enforced by triggers and covered by tests/ipo/test_ipo_schema.py:
  * Source evidence (feed items, sightings) can never be changed or deleted.
  * Derived rows (classifications, events, documents, issues, flags) are append-only. A
    new classifier version adds rows; it never rewrites old ones.
  * A fetch row can be finished once; after that it is frozen.
  * An issuer's ISIN may go from empty to a value, never from one value to another.
  * A subscription snapshot is sealed once its declared rows are stored. A correction is
    a new snapshot for the same issue, captured later, and each snapshot can be
    corrected only once (corrections form a chain).

Every *_at column is UTC ISO-8601 with microseconds ('...+00:00'), enforced by CHECKs,
so point-in-time comparisons on the stored text are exact. Dates are 'YYYY-MM-DD'.

A released migration is never edited: its checksum is recorded in schema_migrations.
"""
from __future__ import annotations

import sqlite3

APPLICATION_ID = int.from_bytes(b"IPO1", "big")   # same value as catalystiq.ipo.config

_TS = ("[0-9][0-9][0-9][0-9]-[0-9][0-9]-[0-9][0-9]T[0-9][0-9]:[0-9][0-9]:[0-9][0-9]"
       ".[0-9][0-9][0-9][0-9][0-9][0-9]+00:00")
_DATE = "[0-9][0-9][0-9][0-9]-[0-9][0-9]-[0-9][0-9]"
_ISIN = "IN[A-Z0-9][A-Z0-9][A-Z0-9][A-Z0-9][A-Z0-9][A-Z0-9][A-Z0-9][A-Z0-9][A-Z0-9][0-9]"


def _ts(col: str, *, null: bool = False) -> str:
    check = f"{col} GLOB '{_TS}'"
    return f"CHECK ({col} IS NULL OR {check})" if null else f"CHECK ({check})"


def _date(col: str) -> str:
    return f"CHECK ({col} IS NULL OR {col} GLOB '{_DATE}')"


DOC_TYPES = ("'draft_offer_document','red_herring_prospectus','prospectus','advertisement',"
             "'other_ipo_document'")
EVENT_TYPES = ("'draft_filed','rhp_filed','prospectus_filed','advertisement_filed',"
               "'other_document_filed','listing_circular','trade_for_trade_circular'")
FLAGS = ("'malformed_item','unknown_document_code','invalid_isin','unparsed_pub_date',"
         "'unexpected_link_host','isin_conflict','name_differs_for_isin',"
         "'possible_duplicate_issuer','feed_gap_suspected'")
CATEGORIES = ("'QIB','QIB_EX_ANCHOR','NII','NII_BIG','NII_SMALL','RETAIL','EMPLOYEE',"
              "'SHAREHOLDER','POLICYHOLDER','ANCHOR','TOTAL'")

TABLES = [
    f"""CREATE TABLE ipo_fetch_log (
  id                    INTEGER PRIMARY KEY,
  feed                  TEXT NOT NULL,
  url                   TEXT NOT NULL,
  watcher_version       INTEGER NOT NULL CHECK (watcher_version >= 1),
  started_at            TEXT NOT NULL {_ts('started_at')},
  finished_at           TEXT {_ts('finished_at', null=True)},
  status                TEXT NOT NULL CHECK (status IN ('running','ok','stale','error')),
  http_status           INTEGER,
  bytes_compressed      INTEGER,
  bytes_decoded         INTEGER,
  duration_ms           INTEGER,
  feed_built_at         TEXT {_ts('feed_built_at', null=True)},
  feed_built_at_raw     TEXT,
  items_seen            INTEGER,
  items_new             INTEGER,
  items_malformed       INTEGER,
  oldest_item_date      TEXT {_date('oldest_item_date')},
  newest_item_date      TEXT {_date('newest_item_date')},
  overlap_with_previous INTEGER,
  gap_suspected         INTEGER CHECK (gap_suspected IN (0,1)),
  error_kind            TEXT CHECK (error_kind IN ('network','http','size_limit','parse','forbidden_xml',
                                                   'storage','abandoned')),
  error                 TEXT,
  CHECK ((status = 'running') = (finished_at IS NULL)),
  CHECK ((status = 'error') = (error_kind IS NOT NULL))
)""",
    f"""CREATE TABLE ipo_feed_items (
  id                  INTEGER PRIMARY KEY,
  feed                TEXT NOT NULL,
  item_key            TEXT NOT NULL CHECK (length(item_key) = 64),
  item_key_version    INTEGER NOT NULL CHECK (item_key_version >= 1),
  raw_item            TEXT NOT NULL,
  title_raw           TEXT,
  link                TEXT,
  description_raw     TEXT,
  pub_date_raw        TEXT,
  first_seen_at       TEXT NOT NULL {_ts('first_seen_at')},
  first_seen_fetch_id INTEGER REFERENCES ipo_fetch_log(id),
  UNIQUE (feed, item_key)
)""",
    """CREATE TABLE ipo_item_sightings (
  fetch_id INTEGER NOT NULL REFERENCES ipo_fetch_log(id),
  position INTEGER NOT NULL CHECK (position >= 0),
  item_id  INTEGER NOT NULL REFERENCES ipo_feed_items(id),
  PRIMARY KEY (fetch_id, position)
)""",
    f"""CREATE TABLE ipo_item_classifications (
  id                 INTEGER PRIMARY KEY,
  item_id            INTEGER NOT NULL REFERENCES ipo_feed_items(id),
  classifier_version INTEGER NOT NULL CHECK (classifier_version >= 1),
  classified_at      TEXT NOT NULL {_ts('classified_at')},
  relevance          TEXT NOT NULL CHECK (relevance IN ('ipo_document','ipo_circular','not_ipo','malformed')),
  doc_type_raw       TEXT,
  doc_type           TEXT CHECK (doc_type IN ({DOC_TYPES})),
  circular_kind      TEXT CHECK (circular_kind IN ('listing','trade_for_trade')),
  board              TEXT NOT NULL CHECK (board IN ('mainboard','sme','unknown')),
  company_name       TEXT,
  name_key           TEXT,
  isin               TEXT CHECK (isin IS NULL OR isin GLOB '{_ISIN}'),
  pub_date           TEXT {_date('pub_date')},
  reasons_json       TEXT NOT NULL CHECK (json_valid(reasons_json)),
  UNIQUE (item_id, classifier_version),
  CHECK ((relevance = 'ipo_document') = (doc_type IS NOT NULL)),
  CHECK ((relevance = 'ipo_circular') = (circular_kind IS NOT NULL)),
  CHECK (relevance NOT IN ('ipo_document','ipo_circular')
         OR (company_name IS NOT NULL AND name_key IS NOT NULL))
)""",
    f"""CREATE TABLE ipo_issuers (
  id                 INTEGER PRIMARY KEY,
  name_key           TEXT NOT NULL UNIQUE,
  loose_key          TEXT NOT NULL,
  display_name       TEXT NOT NULL,
  isin               TEXT UNIQUE CHECK (isin IS NULL OR isin GLOB '{_ISIN}'),
  first_seen_at      TEXT NOT NULL {_ts('first_seen_at')},
  first_seen_item_id INTEGER NOT NULL REFERENCES ipo_feed_items(id)
)""",
    f"""CREATE TABLE ipo_issues (
  id                     INTEGER PRIMARY KEY,
  issuer_id              INTEGER NOT NULL REFERENCES ipo_issuers(id),
  first_evidence_item_id INTEGER NOT NULL REFERENCES ipo_feed_items(id),
  created_at             TEXT NOT NULL {_ts('created_at')}
)""",
    f"""CREATE TABLE ipo_events (
  id                INTEGER PRIMARY KEY,
  issuer_id         INTEGER NOT NULL REFERENCES ipo_issuers(id),
  issue_id          INTEGER REFERENCES ipo_issues(id),
  event_type        TEXT NOT NULL CHECK (event_type IN ({EVENT_TYPES})),
  event_date        TEXT {_date('event_date')},
  link              TEXT,
  source_item_id    INTEGER NOT NULL REFERENCES ipo_feed_items(id),
  classification_id INTEGER NOT NULL REFERENCES ipo_item_classifications(id),
  detected_at       TEXT NOT NULL {_ts('detected_at')},
  UNIQUE (source_item_id, event_type),
  UNIQUE (event_type, link),
  CHECK ((event_type IN ('draft_filed','other_document_filed')) = (issue_id IS NULL))
)""",
    f"""CREATE TABLE ipo_documents (
  id             INTEGER PRIMARY KEY,
  url            TEXT NOT NULL UNIQUE CHECK (url GLOB 'https://nsearchives.nseindia.com/*'),
  doc_type       TEXT NOT NULL CHECK (doc_type IN ({DOC_TYPES},'listing_circular','trade_for_trade_circular')),
  issuer_id      INTEGER NOT NULL REFERENCES ipo_issuers(id),
  issue_id       INTEGER REFERENCES ipo_issues(id),
  source_item_id INTEGER NOT NULL REFERENCES ipo_feed_items(id),
  registered_at  TEXT NOT NULL {_ts('registered_at')}
)""",
    f"""CREATE TABLE ipo_subscription_snapshots (
  id                     INTEGER PRIMARY KEY,
  issue_id               INTEGER NOT NULL REFERENCES ipo_issues(id),
  source_kind            TEXT NOT NULL CHECK (source_kind IN ('owner_capture','official_document',
                                                              'licensed_feed','permitted_api')),
  source_ref             TEXT NOT NULL CHECK (length(trim(source_ref)) > 0),
  as_of                  TEXT NOT NULL {_ts('as_of')},
  as_of_raw              TEXT NOT NULL,
  captured_at            TEXT NOT NULL {_ts('captured_at')},
  is_final               INTEGER NOT NULL CHECK (is_final IN (0,1)),
  row_count              INTEGER NOT NULL CHECK (row_count >= 1),
  supersedes_snapshot_id INTEGER UNIQUE REFERENCES ipo_subscription_snapshots(id),
  notes                  TEXT
)""",
    f"""CREATE TABLE ipo_subscription_rows (
  snapshot_id      INTEGER NOT NULL REFERENCES ipo_subscription_snapshots(id),
  category         TEXT NOT NULL CHECK (category IN ({CATEGORIES})),
  shares_offered   INTEGER CHECK (shares_offered IS NULL OR shares_offered > 0),
  shares_bid       INTEGER CHECK (shares_bid IS NULL OR shares_bid >= 0),
  times_subscribed REAL CHECK (times_subscribed IS NULL OR times_subscribed >= 0),
  applications     INTEGER CHECK (applications IS NULL OR applications >= 0),
  PRIMARY KEY (snapshot_id, category),
  CHECK (times_subscribed IS NOT NULL OR (shares_offered IS NOT NULL AND shares_bid IS NOT NULL))
)""",
    f"""CREATE TABLE ipo_quality_flags (
  id               INTEGER PRIMARY KEY,
  flag             TEXT NOT NULL CHECK (flag IN ({FLAGS})),
  severity         TEXT NOT NULL CHECK (severity IN ('info','warning','error')),
  item_id          INTEGER REFERENCES ipo_feed_items(id),
  fetch_id         INTEGER REFERENCES ipo_fetch_log(id),
  issuer_id        INTEGER REFERENCES ipo_issuers(id),
  detail_json      TEXT NOT NULL CHECK (json_valid(detail_json)),
  detector_version INTEGER NOT NULL CHECK (detector_version >= 1),
  flagged_at       TEXT NOT NULL {_ts('flagged_at')},
  CHECK (item_id IS NOT NULL OR fetch_id IS NOT NULL OR issuer_id IS NOT NULL)
)""",
]

INDEXES = [
    "CREATE INDEX idx_ipo_fetch_feed ON ipo_fetch_log(feed, id)",
    "CREATE INDEX idx_ipo_sightings_item ON ipo_item_sightings(item_id)",
    "CREATE INDEX idx_ipo_issuers_loose ON ipo_issuers(loose_key)",
    "CREATE INDEX idx_ipo_issues_issuer ON ipo_issues(issuer_id)",
    "CREATE INDEX idx_ipo_events_issuer ON ipo_events(issuer_id)",
    "CREATE INDEX idx_ipo_events_issue ON ipo_events(issue_id)",
    "CREATE INDEX idx_ipo_events_date ON ipo_events(event_date)",
    "CREATE INDEX idx_ipo_snapshots_issue ON ipo_subscription_snapshots(issue_id, captured_at)",
    "CREATE INDEX idx_ipo_flags_flag ON ipo_quality_flags(flag)",
]


def _forbid(table: str, *, update: str | None, delete: str = "rows may not be deleted") -> list[str]:
    """Triggers refusing every UPDATE (if `update` is a message) and every DELETE on `table`."""
    out = []
    if update is not None:
        out.append(f"CREATE TRIGGER {table}_no_update BEFORE UPDATE ON {table} "
                   f"BEGIN SELECT RAISE(ABORT, '{table}: {update}'); END")
    out.append(f"CREATE TRIGGER {table}_no_delete BEFORE DELETE ON {table} "
               f"BEGIN SELECT RAISE(ABORT, '{table}: {delete}'); END")
    return out


TRIGGERS = [
    # fetch log: identity fixed; a running fetch may be finished once, then it is frozen
    """CREATE TRIGGER ipo_fetch_log_identity BEFORE UPDATE ON ipo_fetch_log
WHEN NEW.id IS NOT OLD.id OR NEW.feed IS NOT OLD.feed OR NEW.url IS NOT OLD.url
  OR NEW.watcher_version IS NOT OLD.watcher_version OR NEW.started_at IS NOT OLD.started_at
BEGIN SELECT RAISE(ABORT, 'ipo_fetch_log: identity fields are immutable'); END""",
    """CREATE TRIGGER ipo_fetch_log_frozen BEFORE UPDATE ON ipo_fetch_log WHEN OLD.status <> 'running'
BEGIN SELECT RAISE(ABORT, 'ipo_fetch_log: a finished fetch cannot be modified'); END""",
    *_forbid("ipo_fetch_log", update=None),
    *_forbid("ipo_feed_items", update="source evidence is immutable"),
    *_forbid("ipo_item_sightings", update="sightings are immutable"),
    *_forbid("ipo_item_classifications", update="classifications are append-only"),
    # issuers: only an empty ISIN may be filled in, once
    """CREATE TRIGGER ipo_issuers_identity BEFORE UPDATE ON ipo_issuers
WHEN NEW.id IS NOT OLD.id OR NEW.name_key IS NOT OLD.name_key OR NEW.loose_key IS NOT OLD.loose_key
  OR NEW.display_name IS NOT OLD.display_name OR NEW.first_seen_at IS NOT OLD.first_seen_at
  OR NEW.first_seen_item_id IS NOT OLD.first_seen_item_id
  OR (OLD.isin IS NOT NULL AND NEW.isin IS NOT OLD.isin)
BEGIN SELECT RAISE(ABORT, 'ipo_issuers: identity is immutable; an ISIN may only be set once'); END""",
    *_forbid("ipo_issuers", update=None),
    *_forbid("ipo_issues", update="issues are immutable"),
    """CREATE TRIGGER ipo_events_same_issuer BEFORE INSERT ON ipo_events
WHEN NEW.issue_id IS NOT NULL AND (SELECT issuer_id FROM ipo_issues WHERE id = NEW.issue_id) IS NOT NEW.issuer_id
BEGIN SELECT RAISE(ABORT, 'ipo_events: the issue belongs to a different issuer'); END""",
    *_forbid("ipo_events", update="events are immutable"),
    *_forbid("ipo_documents", update="the document registry is immutable"),
    # snapshots: a correction belongs to the same issue and is captured after what it corrects
    """CREATE TRIGGER ipo_snapshots_correction BEFORE INSERT ON ipo_subscription_snapshots
WHEN NEW.supersedes_snapshot_id IS NOT NULL AND (
     (SELECT issue_id FROM ipo_subscription_snapshots WHERE id = NEW.supersedes_snapshot_id) IS NOT NEW.issue_id
  OR (SELECT captured_at FROM ipo_subscription_snapshots WHERE id = NEW.supersedes_snapshot_id) > NEW.captured_at)
BEGIN SELECT RAISE(ABORT, 'ipo_subscription_snapshots: a correction must be for the same issue and captured later'); END""",
    *_forbid("ipo_subscription_snapshots", update="snapshots are immutable; record a correction instead"),
    """CREATE TRIGGER ipo_rows_sealed BEFORE INSERT ON ipo_subscription_rows
WHEN (SELECT count(*) FROM ipo_subscription_rows WHERE snapshot_id = NEW.snapshot_id)
     >= (SELECT row_count FROM ipo_subscription_snapshots WHERE id = NEW.snapshot_id)
BEGIN SELECT RAISE(ABORT, 'ipo_subscription_rows: this snapshot is sealed'); END""",
    *_forbid("ipo_subscription_rows", update="snapshot rows are immutable"),
    *_forbid("ipo_quality_flags", update="flags are append-only"),
]

EXPECTED_TABLES = {
    "ipo_fetch_log", "ipo_feed_items", "ipo_item_sightings", "ipo_item_classifications",
    "ipo_issuers", "ipo_issues", "ipo_events", "ipo_documents",
    "ipo_subscription_snapshots", "ipo_subscription_rows", "ipo_quality_flags",
}


def up(conn: sqlite3.Connection) -> None:
    for statement in TABLES + INDEXES + TRIGGERS:
        conn.execute(statement)
    conn.execute(f"PRAGMA application_id={APPLICATION_ID}")


def verify(conn: sqlite3.Connection, has_backup: bool) -> list[tuple[str, str]]:
    tables = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    missing = EXPECTED_TABLES - tables
    if missing:
        raise RuntimeError(f"i0001: tables missing after migration: {sorted(missing)}")
    triggers = conn.execute("SELECT count(*) FROM sqlite_master WHERE type='trigger'").fetchone()[0]
    if triggers != len(TRIGGERS):
        raise RuntimeError(f"i0001: expected {len(TRIGGERS)} triggers, found {triggers}")
    if conn.execute("PRAGMA application_id").fetchone()[0] != APPLICATION_ID:
        raise RuntimeError("i0001: application_id was not set")
    return [("i0001 tables", f"{len(EXPECTED_TABLES)} created"),
            ("i0001 triggers", f"{triggers} installed"),
            ("i0001 application_id", "IPO1")]
