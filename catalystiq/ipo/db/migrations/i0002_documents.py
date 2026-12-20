"""i0002: IPO documents, their pages and the facts read from them (phase I2).

Adds six tables to the IPO database:
  * ipo_downloads     every download attempt, failures included;
  * ipo_files         each stored file, named by its SHA-256 (the bytes live on disk, unchanged);
  * ipo_zip_members   what each downloaded zip holds, and which of its PDFs were stored;
  * ipo_readings      each reading of a PDF's text, including the ones that failed;
  * ipo_pages         the text of every page of a reading, with the page's printed label;
  * ipo_facts         details read from those pages, each with its page and a verbatim quote.

Nothing in i0001 changes.

Ownership rules, enforced by triggers and covered by tests/ipo/test_ipo_docs_schema.py:
  * A download is linked to a registered document and must use that document's own
    URL. So only links the watcher found in NSE's feeds can be logged as downloaded.
  * A download row can be finished once; after that it is frozen.
  * Files, zip members, readings, pages and facts are append-only: never changed or deleted.
  * A fact marked 'verified' must quote its page exactly: the database itself checks
    that the quote is in that page's stored text, and that the value is in the quote.
  * A fact can only cite a reading of a file that came from its own document, either
    directly or as a PDF inside that document's zip. Its document must belong to the
    same issuer (and the same issue, when the document has one).

Every *_at column is UTC ISO-8601 with microseconds ('...+00:00'), as in i0001.

A released migration is never edited: its checksum is recorded in schema_migrations.
"""
from __future__ import annotations

import re
import sqlite3

_TS = ("[0-9][0-9][0-9][0-9]-[0-9][0-9]-[0-9][0-9]T[0-9][0-9]:[0-9][0-9]:[0-9][0-9]"
       ".[0-9][0-9][0-9][0-9][0-9][0-9]+00:00")
_SNAKE = "GLOB '[a-z]*' AND {col} NOT GLOB '*[^a-z0-9_]*'"


def _ts(col: str, *, null: bool = False) -> str:
    check = f"{col} GLOB '{_TS}'"
    return f"CHECK ({col} IS NULL OR {check})" if null else f"CHECK ({check})"


def _snake(col: str) -> str:
    return f"CHECK ({col} {_SNAKE.format(col=col)})"


# Canonical number text: digits, at most one decimal point, no thousands separators.
_NUMBER = "value GLOB '[0-9]*' AND value NOT GLOB '*[^0-9.]*' AND value NOT GLOB '*.*.*' AND value NOT GLOB '*.'"

TABLES = [
    f"""CREATE TABLE ipo_downloads (
  id          INTEGER PRIMARY KEY,
  document_id INTEGER NOT NULL REFERENCES ipo_documents(id),
  url         TEXT NOT NULL CHECK (url GLOB 'https://nsearchives.nseindia.com/*'),
  started_at  TEXT NOT NULL {_ts('started_at')},
  finished_at TEXT {_ts('finished_at', null=True)},
  status      TEXT NOT NULL CHECK (status IN ('running','ok','error')),
  http_status INTEGER,
  bytes       INTEGER CHECK (bytes IS NULL OR bytes >= 0),
  duration_ms INTEGER CHECK (duration_ms IS NULL OR duration_ms >= 0),
  file_id     INTEGER REFERENCES ipo_files(id),
  error_kind  TEXT CHECK (error_kind IN ('network','http','size_limit','content','zip_limit','storage',
                                         'abandoned')),
  error       TEXT,
  CHECK ((status = 'running') = (finished_at IS NULL)),
  CHECK ((status = 'ok') = (file_id IS NOT NULL)),
  CHECK ((status = 'error') = (error_kind IS NOT NULL))
)""",
    f"""CREATE TABLE ipo_files (
  id              INTEGER PRIMARY KEY,
  sha256          TEXT NOT NULL UNIQUE CHECK (length(sha256) = 64 AND sha256 NOT GLOB '*[^0-9a-f]*'),
  size_bytes      INTEGER NOT NULL CHECK (size_bytes > 0),
  kind            TEXT NOT NULL CHECK (kind IN ('pdf','zip')),
  first_stored_at TEXT NOT NULL {_ts('first_stored_at')}
)""",
    f"""CREATE TABLE ipo_zip_members (
  zip_file_id  INTEGER NOT NULL REFERENCES ipo_files(id),
  member_index INTEGER NOT NULL CHECK (member_index >= 0),
  member_name  TEXT NOT NULL,
  size_bytes   INTEGER NOT NULL CHECK (size_bytes >= 0),
  outcome      TEXT NOT NULL CHECK (outcome IN ('stored','not_pdf','folder','encrypted')),
  file_id      INTEGER REFERENCES ipo_files(id),
  recorded_at  TEXT NOT NULL {_ts('recorded_at')},
  PRIMARY KEY (zip_file_id, member_index),
  CHECK ((outcome = 'stored') = (file_id IS NOT NULL))
)""",
    f"""CREATE TABLE ipo_readings (
  id              INTEGER PRIMARY KEY,
  file_id         INTEGER NOT NULL REFERENCES ipo_files(id),
  reader          TEXT NOT NULL CHECK (reader IN ('pypdf')),
  reader_version  TEXT NOT NULL CHECK (length(reader_version) > 0),
  read_at         TEXT NOT NULL {_ts('read_at')},
  outcome         TEXT NOT NULL CHECK (outcome IN ('text','no_text','encrypted','unreadable')),
  page_count      INTEGER CHECK (page_count IS NULL OR page_count >= 1),
  pages_with_text INTEGER CHECK (pages_with_text IS NULL OR pages_with_text BETWEEN 0 AND page_count),
  has_page_labels INTEGER CHECK (has_page_labels IN (0,1)),
  error           TEXT,
  UNIQUE (file_id, reader, reader_version),
  CHECK (CASE WHEN outcome IN ('text','no_text')
              THEN page_count IS NOT NULL AND pages_with_text IS NOT NULL AND has_page_labels IS NOT NULL
              ELSE page_count IS NULL AND pages_with_text IS NULL AND has_page_labels IS NULL END),
  CHECK (outcome <> 'text' OR pages_with_text > 0),
  CHECK (outcome <> 'no_text' OR pages_with_text = 0),
  CHECK ((outcome IN ('encrypted','unreadable')) = (error IS NOT NULL))
)""",
    """CREATE TABLE ipo_pages (
  reading_id INTEGER NOT NULL REFERENCES ipo_readings(id),
  page_index INTEGER NOT NULL CHECK (page_index >= 1),
  page_label TEXT,
  text       TEXT NOT NULL,
  PRIMARY KEY (reading_id, page_index)
)""",
    f"""CREATE TABLE ipo_facts (
  id                INTEGER PRIMARY KEY,
  issuer_id         INTEGER NOT NULL REFERENCES ipo_issuers(id),
  issue_id          INTEGER REFERENCES ipo_issues(id),
  document_id       INTEGER NOT NULL REFERENCES ipo_documents(id),
  reading_id        INTEGER NOT NULL REFERENCES ipo_readings(id),
  page_index        INTEGER NOT NULL CHECK (page_index >= 1),
  field             TEXT NOT NULL {_snake('field')},
  value             TEXT NOT NULL CHECK (length(value) > 0),
  unit              TEXT NOT NULL {_snake('unit')},
  value_raw         TEXT NOT NULL CHECK (length(value_raw) > 0),
  quote             TEXT NOT NULL CHECK (length(trim(quote)) > 0 AND length(quote) <= 1000),
  check_status      TEXT NOT NULL CHECK (check_status IN ('verified','unverified')),
  check_detail      TEXT,
  extractor         TEXT NOT NULL CHECK (extractor IN ('rules','claude','owner')),
  extractor_version INTEGER NOT NULL CHECK (extractor_version >= 1),
  rule              TEXT,
  model             TEXT,
  prompt_version    TEXT,
  extracted_at      TEXT NOT NULL {_ts('extracted_at')},
  UNIQUE (document_id, reading_id, field, value, extractor, extractor_version),
  CHECK (instr(quote, value_raw) > 0),
  CHECK ((check_status = 'unverified') = (check_detail IS NOT NULL)),
  CHECK ((extractor = 'rules') = (rule IS NOT NULL)),
  CHECK (CASE WHEN extractor = 'claude' THEN model IS NOT NULL AND prompt_version IS NOT NULL
              ELSE model IS NULL AND prompt_version IS NULL END),
  CHECK (unit <> 'date' OR value GLOB '[0-9][0-9][0-9][0-9]-[0-9][0-9]-[0-9][0-9]'),
  CHECK (unit NOT IN ('inr','inr_per_share','shares') OR ({_NUMBER}))
)""",
]

INDEXES = [
    "CREATE INDEX idx_ipo_downloads_document ON ipo_downloads(document_id, id)",
    "CREATE INDEX idx_ipo_downloads_file ON ipo_downloads(file_id)",
    "CREATE INDEX idx_ipo_zip_members_file ON ipo_zip_members(file_id)",
    "CREATE INDEX idx_ipo_readings_file ON ipo_readings(file_id)",
    "CREATE INDEX idx_ipo_facts_issue ON ipo_facts(issue_id, field)",
    "CREATE INDEX idx_ipo_facts_document ON ipo_facts(document_id)",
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
    # downloads: only a registered document's own URL; identity fixed; finished once, then frozen
    """CREATE TRIGGER ipo_downloads_registered_url BEFORE INSERT ON ipo_downloads
WHEN NEW.url IS NOT (SELECT url FROM ipo_documents WHERE id = NEW.document_id)
BEGIN SELECT RAISE(ABORT, 'ipo_downloads: the URL must be the registered document''s own URL'); END""",
    """CREATE TRIGGER ipo_downloads_identity BEFORE UPDATE ON ipo_downloads
WHEN NEW.id IS NOT OLD.id OR NEW.document_id IS NOT OLD.document_id OR NEW.url IS NOT OLD.url
  OR NEW.started_at IS NOT OLD.started_at
BEGIN SELECT RAISE(ABORT, 'ipo_downloads: identity fields are immutable'); END""",
    """CREATE TRIGGER ipo_downloads_frozen BEFORE UPDATE ON ipo_downloads WHEN OLD.status <> 'running'
BEGIN SELECT RAISE(ABORT, 'ipo_downloads: a finished download cannot be modified'); END""",
    *_forbid("ipo_downloads", update=None),
    *_forbid("ipo_files", update="stored files are immutable"),
    # zip members: listed under a zip; a stored member is a PDF
    """CREATE TRIGGER ipo_zip_members_kinds BEFORE INSERT ON ipo_zip_members
WHEN (SELECT kind FROM ipo_files WHERE id = NEW.zip_file_id) IS NOT 'zip'
  OR (NEW.file_id IS NOT NULL AND (SELECT kind FROM ipo_files WHERE id = NEW.file_id) IS NOT 'pdf')
BEGIN SELECT RAISE(ABORT, 'ipo_zip_members: members belong to a zip, and only PDFs are stored'); END""",
    *_forbid("ipo_zip_members", update="zip members are immutable"),
    # readings: only of PDFs
    """CREATE TRIGGER ipo_readings_pdf_only BEFORE INSERT ON ipo_readings
WHEN (SELECT kind FROM ipo_files WHERE id = NEW.file_id) IS NOT 'pdf'
BEGIN SELECT RAISE(ABORT, 'ipo_readings: only PDF files are read'); END""",
    *_forbid("ipo_readings", update="readings are immutable"),
    # pages: only for a reading that produced pages, and within its page count
    """CREATE TRIGGER ipo_pages_fit_reading BEFORE INSERT ON ipo_pages
WHEN NEW.page_index > (SELECT page_count FROM ipo_readings WHERE id = NEW.reading_id
                       AND outcome IN ('text','no_text'))
  OR (SELECT page_count FROM ipo_readings WHERE id = NEW.reading_id
      AND outcome IN ('text','no_text')) IS NULL
BEGIN SELECT RAISE(ABORT, 'ipo_pages: the page is outside its reading'); END""",
    *_forbid("ipo_pages", update="page text is immutable"),
    # facts: the same issuer and issue as their document; the reading's file came from that document
    """CREATE TRIGGER ipo_facts_provenance BEFORE INSERT ON ipo_facts
WHEN (SELECT issuer_id FROM ipo_documents WHERE id = NEW.document_id) IS NOT NEW.issuer_id
  OR (NEW.issue_id IS NOT NULL AND (SELECT issuer_id FROM ipo_issues WHERE id = NEW.issue_id) IS NOT NEW.issuer_id)
  OR ((SELECT issue_id FROM ipo_documents WHERE id = NEW.document_id) IS NOT NULL
      AND (SELECT issue_id FROM ipo_documents WHERE id = NEW.document_id) IS NOT NEW.issue_id)
  OR NOT EXISTS (
       SELECT 1 FROM ipo_downloads d JOIN ipo_readings r ON r.id = NEW.reading_id
       WHERE d.document_id = NEW.document_id AND d.status = 'ok'
         AND (d.file_id = r.file_id
              OR EXISTS (SELECT 1 FROM ipo_zip_members z WHERE z.zip_file_id = d.file_id AND z.file_id = r.file_id)))
BEGIN SELECT RAISE(ABORT, 'ipo_facts: the fact must come from a file of its own document, issuer and issue'); END""",
    # facts: 'verified' means the quote is on that page, character for character
    """CREATE TRIGGER ipo_facts_verified_quote BEFORE INSERT ON ipo_facts
WHEN NEW.check_status = 'verified' AND coalesce(
       (SELECT instr(text, NEW.quote) FROM ipo_pages WHERE reading_id = NEW.reading_id
        AND page_index = NEW.page_index), 0) = 0
BEGIN SELECT RAISE(ABORT, 'ipo_facts: a verified fact must quote its page exactly'); END""",
    *_forbid("ipo_facts", update="facts are append-only"),
]

EXPECTED_TABLES = {"ipo_downloads", "ipo_files", "ipo_zip_members", "ipo_readings", "ipo_pages", "ipo_facts"}
TRIGGER_NAMES = frozenset(re.findall(r"CREATE TRIGGER (\w+)", " ".join(TRIGGERS)))
# The i0001 tables these reference; they must hold exactly the same rows after the upgrade.
I0001_TABLES = ("ipo_fetch_log", "ipo_feed_items", "ipo_item_sightings", "ipo_item_classifications",
                "ipo_issuers", "ipo_issues", "ipo_events", "ipo_documents", "ipo_subscription_snapshots",
                "ipo_subscription_rows", "ipo_quality_flags")


def up(conn: sqlite3.Connection) -> None:
    for statement in TABLES + INDEXES + TRIGGERS:
        conn.execute(statement)


def verify(conn: sqlite3.Connection, has_backup: bool) -> list[tuple[str, str]]:
    """Checks only this migration's own objects, so it holds whatever later migrations add."""
    tables = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    missing = EXPECTED_TABLES - tables
    if missing:
        raise RuntimeError(f"i0002: tables missing after migration: {sorted(missing)}")
    triggers = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='trigger'")}
    if TRIGGER_NAMES - triggers or len(TRIGGER_NAMES) != len(TRIGGERS):
        raise RuntimeError(f"i0002: triggers missing after migration: {sorted(TRIGGER_NAMES - triggers)}")
    for table in EXPECTED_TABLES:
        if conn.execute(f"SELECT count(*) FROM {table}").fetchone()[0]:
            raise RuntimeError(f"i0002: new table {table} is not empty")
    checks = [("i0002 tables", f"{len(EXPECTED_TABLES)} created"),
              ("i0002 triggers", f"{len(TRIGGER_NAMES)} installed")]
    if has_backup:          # an upgrade: the backup is attached as 'pre'; i0001's rows must be untouched
        for table in I0001_TABLES:
            counts = [conn.execute(sql).fetchone()[0] for sql in (
                f"SELECT count(*) FROM main.{table}", f"SELECT count(*) FROM pre.{table}",
                f"SELECT count(*) FROM (SELECT * FROM main.{table} EXCEPT SELECT * FROM pre.{table})",
                f"SELECT count(*) FROM (SELECT * FROM pre.{table} EXCEPT SELECT * FROM main.{table})")]
            if counts[0] != counts[1] or counts[2] or counts[3]:
                raise RuntimeError(f"i0002: {table} differs from the backup after the upgrade")
        checks.append(("i0002 existing rows", f"{len(I0001_TABLES)} tables unchanged"))
    return checks
