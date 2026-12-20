"""Ordered registry of the IPO database's own migrations (i0001...).

The same rules as the main chain apply:
  * Migrations are forward-only and numbered. A released migration is never edited:
    its checksum is recorded in schema_migrations.
  * Each `up(conn)` runs inside the runner's single transaction.

This chain is separate from the main database's m0001-m0003; the main chain's next
migration is m0004, Phase B2, which is unaffected by anything here.

Why i0001 is registered with `_verify_i0001` rather than its own `verify`: the shared runner
applies every pending `up` before it runs any `verify`. i0001's own verify counts every
trigger in the database, which was exact while i0001 was the whole chain. On a new
database it would now also count i0002's triggers and fail. i0001 is released and cannot
be edited, so the registry gives it the same three checks, with the trigger count limited
to i0001's own triggers. Existing databases are unaffected: they ran i0001 long ago.
"""
from __future__ import annotations

import re
import sqlite3
from pathlib import Path

from catalystiq.database.migrations import Migration

from . import i0001_watcher, i0002_documents, i0003_extraction_runs

_I0001_TRIGGERS = frozenset(re.findall(r"CREATE TRIGGER (\w+)", " ".join(i0001_watcher.TRIGGERS)))


def _verify_i0001(conn: sqlite3.Connection, has_backup: bool) -> list[tuple[str, str]]:
    """i0001's own checks (tables, triggers, application_id), counting only i0001's triggers."""
    tables = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    missing = i0001_watcher.EXPECTED_TABLES - tables
    if missing:
        raise RuntimeError(f"i0001: tables missing after migration: {sorted(missing)}")
    names = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='trigger'")}
    found = len(names & _I0001_TRIGGERS)
    if found != len(i0001_watcher.TRIGGERS) or len(_I0001_TRIGGERS) != len(i0001_watcher.TRIGGERS):
        raise RuntimeError(f"i0001: expected {len(i0001_watcher.TRIGGERS)} triggers, found {found}")
    if conn.execute("PRAGMA application_id").fetchone()[0] != i0001_watcher.APPLICATION_ID:
        raise RuntimeError("i0001: application_id was not set")
    return [("i0001 tables", f"{len(i0001_watcher.EXPECTED_TABLES)} created"),
            ("i0001 triggers", f"{found} installed"),
            ("i0001 application_id", "IPO1")]


IPO_MIGRATIONS: list[Migration] = [
    Migration(1, "watcher", i0001_watcher.up, _verify_i0001, Path(i0001_watcher.__file__)),
    Migration(2, "documents", i0002_documents.up, i0002_documents.verify, Path(i0002_documents.__file__)),
    Migration(3, "extraction_runs", i0003_extraction_runs.up, i0003_extraction_runs.verify,
              Path(i0003_extraction_runs.__file__)),
]
IPO_LATEST_VERSION = IPO_MIGRATIONS[-1].version
