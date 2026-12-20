"""IPO database migration i0003: a log of every rules run over a document's pages (phase I2, step B).

Adds one table:
  * ipo_extraction_runs  which rules version read which document's pages, when, and how
                         many details it found. There is one row per document, reading and
                         rules version: the same rules over the same pages always give the
                         same answer, so a run is never repeated.

Why a log as well as the facts: a fact row shows what a rules version found, but only a run
row shows that the version looked and found nothing. The views take, for each document
file, the latest run at or before the time asked about. So any past state can be shown
exactly, and the findings of newer and older rules are never mixed.

Rules enforced by triggers (tests/ipo/test_ipo_details.py):
  * A run must read a text reading of a file that came from its own document, either
    directly or as a PDF inside that document's zip.
  * Every rules fact belongs to a run of the same document, reading and rules version, and
    that run is recorded before the fact.
  * Runs are append-only: never changed or deleted.

Every *_at column is UTC ISO-8601 with microseconds ('...+00:00'), as in i0001 and i0002.
Nothing in i0001 or i0002 changes. A released migration is never edited: its checksum is
recorded in schema_migrations.
"""
from __future__ import annotations

import re
import sqlite3

_TS = ("[0-9][0-9][0-9][0-9]-[0-9][0-9]-[0-9][0-9]T[0-9][0-9]:[0-9][0-9]:[0-9][0-9]"
       ".[0-9][0-9][0-9][0-9][0-9][0-9]+00:00")

TABLES = [
    f"""CREATE TABLE ipo_extraction_runs (
  id                INTEGER PRIMARY KEY,
  document_id       INTEGER NOT NULL REFERENCES ipo_documents(id),
  reading_id        INTEGER NOT NULL REFERENCES ipo_readings(id),
  extractor         TEXT NOT NULL CHECK (extractor IN ('rules')),
  extractor_version INTEGER NOT NULL CHECK (extractor_version >= 1),
  ran_at            TEXT NOT NULL CHECK (ran_at GLOB '{_TS}'),
  pages_read        INTEGER NOT NULL CHECK (pages_read >= 0),
  details_found     INTEGER NOT NULL CHECK (details_found >= 0),
  UNIQUE (document_id, reading_id, extractor, extractor_version)
)""",
]

TRIGGERS = [
    # a run reads text pages of its own document's file (directly, or a PDF inside its zip)
    """CREATE TRIGGER ipo_extraction_runs_provenance BEFORE INSERT ON ipo_extraction_runs
WHEN NOT EXISTS (
       SELECT 1 FROM ipo_downloads d JOIN ipo_readings r ON r.id = NEW.reading_id
       WHERE d.document_id = NEW.document_id AND d.status = 'ok' AND r.outcome = 'text'
         AND (d.file_id = r.file_id
              OR EXISTS (SELECT 1 FROM ipo_zip_members z WHERE z.zip_file_id = d.file_id AND z.file_id = r.file_id)))
BEGIN SELECT RAISE(ABORT, 'ipo_extraction_runs: a run must read text pages of a file from its own document'); END""",
    """CREATE TRIGGER ipo_extraction_runs_no_update BEFORE UPDATE ON ipo_extraction_runs
BEGIN SELECT RAISE(ABORT, 'ipo_extraction_runs: runs are append-only'); END""",
    """CREATE TRIGGER ipo_extraction_runs_no_delete BEFORE DELETE ON ipo_extraction_runs
BEGIN SELECT RAISE(ABORT, 'ipo_extraction_runs: rows may not be deleted'); END""",
    # every rules fact comes from a recorded run of the same document, reading and version
    """CREATE TRIGGER ipo_facts_rules_need_a_run BEFORE INSERT ON ipo_facts
WHEN NEW.extractor = 'rules' AND NOT EXISTS (
       SELECT 1 FROM ipo_extraction_runs x
       WHERE x.document_id = NEW.document_id AND x.reading_id = NEW.reading_id
         AND x.extractor = 'rules' AND x.extractor_version = NEW.extractor_version)
BEGIN SELECT RAISE(ABORT, 'ipo_facts: a rules fact must belong to a recorded run'); END""",
]

EXPECTED_TABLES = {"ipo_extraction_runs"}
TRIGGER_NAMES = frozenset(re.findall(r"CREATE TRIGGER (\w+)", " ".join(TRIGGERS)))
# The tables of i0001 and i0002; they must hold exactly the same rows after the upgrade.
EARLIER_TABLES = ("ipo_fetch_log", "ipo_feed_items", "ipo_item_sightings", "ipo_item_classifications",
                  "ipo_issuers", "ipo_issues", "ipo_events", "ipo_documents", "ipo_subscription_snapshots",
                  "ipo_subscription_rows", "ipo_quality_flags",
                  "ipo_downloads", "ipo_files", "ipo_zip_members", "ipo_readings", "ipo_pages", "ipo_facts")


def up(conn: sqlite3.Connection) -> None:
    for statement in TABLES + TRIGGERS:
        conn.execute(statement)


def verify(conn: sqlite3.Connection, has_backup: bool) -> list[tuple[str, str]]:
    """Checks only this migration's own objects, so it holds whatever later migrations add."""
    tables = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    missing = EXPECTED_TABLES - tables
    if missing:
        raise RuntimeError(f"i0003: tables missing after migration: {sorted(missing)}")
    triggers = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='trigger'")}
    if TRIGGER_NAMES - triggers or len(TRIGGER_NAMES) != len(TRIGGERS):
        raise RuntimeError(f"i0003: triggers missing after migration: {sorted(TRIGGER_NAMES - triggers)}")
    if conn.execute("SELECT count(*) FROM ipo_extraction_runs").fetchone()[0]:
        raise RuntimeError("i0003: new table ipo_extraction_runs is not empty")
    if conn.execute("SELECT count(*) FROM ipo_facts WHERE extractor = 'rules'").fetchone()[0]:
        raise RuntimeError("i0003: rules facts exist without recorded runs")
    checks = [("i0003 tables", "1 created"), ("i0003 triggers", f"{len(TRIGGER_NAMES)} installed")]
    if has_backup:          # an upgrade: the backup is attached as 'pre'; earlier rows must be untouched
        # only tables the backup has: on an upgrade from v1, i0002's tables are new (i0002 checks them)
        in_backup = {r[0] for r in conn.execute("SELECT name FROM pre.sqlite_master WHERE type='table'")}
        present = [t for t in EARLIER_TABLES if t in tables and t in in_backup]
        for table in present:
            counts = [conn.execute(sql).fetchone()[0] for sql in (
                f"SELECT count(*) FROM main.{table}", f"SELECT count(*) FROM pre.{table}",
                f"SELECT count(*) FROM (SELECT * FROM main.{table} EXCEPT SELECT * FROM pre.{table})",
                f"SELECT count(*) FROM (SELECT * FROM pre.{table} EXCEPT SELECT * FROM main.{table})")]
            if counts[0] != counts[1] or counts[2] or counts[3]:
                raise RuntimeError(f"i0003: {table} differs from the backup after the upgrade")
        checks.append(("i0003 existing rows", f"{len(present)} tables unchanged"))
    return checks
