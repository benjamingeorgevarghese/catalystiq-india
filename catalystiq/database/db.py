"""Connections.

`connect()` never changes a schema: it refuses a database that is missing or
not at the version this code expects, so an unattended collector run can never
migrate (or corrupt) your data. Use `python -m catalystiq.database migrate`.
`create_database()` builds a brand-new database (used by tests and first setup).
"""
from __future__ import annotations

import sqlite3
from pathlib import Path

from .migrations import LATEST_VERSION
from .migrator import apply_to_connection


class SchemaVersionError(Exception):
    """The database is missing or not at the schema version this code requires."""


def _configure(conn: sqlite3.Connection, path: str | Path) -> sqlite3.Connection:
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys=ON")
    conn.execute("PRAGMA busy_timeout=5000")
    if str(path) != ":memory:":
        conn.execute("PRAGMA journal_mode=WAL")
    return conn


def schema_version(conn: sqlite3.Connection) -> int:
    return conn.execute("PRAGMA user_version").fetchone()[0]


def connect(path: str | Path, *, require_current: bool = True) -> sqlite3.Connection:
    """Open an existing database; refuse if it is not at the required schema version."""
    if str(path) != ":memory:" and not Path(path).exists():
        raise SchemaVersionError(f"database {path} does not exist; create it with "
                                 f"`python -m catalystiq.database migrate --create --db {path}`")
    conn = sqlite3.connect(str(path))
    if app_id := conn.execute("PRAGMA application_id").fetchone()[0]:       # checked before any PRAGMA write
        conn.close()
        raise SchemaVersionError(f"database {path} belongs to another application "
                                 f"(application_id {app_id:#x}); refusing to open it")
    conn = _configure(conn, path)
    if require_current:
        version = schema_version(conn)
        if version != LATEST_VERSION:
            conn.close()
            raise SchemaVersionError(
                f"database {path} is at schema v{version}, code requires v{LATEST_VERSION}; "
                f"run `python -m catalystiq.database migrate --db {path}` (a verified backup is taken first)")
    return conn


def create_database(path: str | Path) -> sqlite3.Connection:
    """Create a NEW database at the latest schema (refuses to touch an existing one)."""
    if str(path) != ":memory:" and Path(path).exists():
        raise FileExistsError(f"{path} already exists; use migrate_database() to upgrade it")
    conn = sqlite3.connect(str(path))
    apply_to_connection(conn)
    return _configure(conn, path)
