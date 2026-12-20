"""The IPO database (data/ipo.db), separate from the main CatalystIQ database.

`connect_ipo()` never changes a schema. It refuses any file that is not a CatalystIQ
IPO database at the version this code expects. The SQLite header's application_id
marks IPO files, so the main database can never be opened here by mistake. To create or
upgrade the database: python3 -m catalystiq.ipo migrate [--create].
"""
from __future__ import annotations

import sqlite3
from pathlib import Path

from catalystiq.ipo import config

from .migrations import IPO_LATEST_VERSION, IPO_MIGRATIONS
from .migrator import apply_to_new_connection, header_ids, migrate_ipo_database

__all__ = ["IpoSchemaError", "connect_ipo", "create_ipo_database", "migrate_ipo_database",
           "IPO_LATEST_VERSION", "IPO_MIGRATIONS"]


class IpoSchemaError(Exception):
    """The file is missing, is not an IPO database, or is not at the required schema version."""


def _configure(conn: sqlite3.Connection, path, *, read_only: bool = False) -> sqlite3.Connection:
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys=ON")
    conn.execute("PRAGMA busy_timeout=5000")
    if str(path) != ":memory:" and not read_only:
        conn.execute("PRAGMA journal_mode=WAL")
    return conn


def connect_ipo(path: str | Path = config.IPO_DB_PATH, *, read_only: bool = False) -> sqlite3.Connection:
    """Open an existing IPO database file. Identity and version are checked before anything else."""
    path = Path(path)
    if not path.exists():
        raise IpoSchemaError(f"IPO database {path} does not exist; create it with "
                             f"`python3 -m catalystiq.ipo migrate --create`")
    uri = path.resolve().as_uri() + ("?mode=ro" if read_only else "")
    conn = sqlite3.connect(uri, uri=True)
    try:
        app_id, version = header_ids(conn)
        if app_id != config.IPO_APPLICATION_ID:
            raise IpoSchemaError(f"{path} is not a CatalystIQ IPO database "
                                 f"(application_id {app_id:#x}); refusing to open it")
        if version != IPO_LATEST_VERSION:
            raise IpoSchemaError(f"IPO database {path} is at schema v{version}, code requires "
                                 f"v{IPO_LATEST_VERSION}; run `python3 -m catalystiq.ipo migrate` "
                                 f"(a verified backup is taken first)")
    except BaseException:
        conn.close()
        raise
    return _configure(conn, path, read_only=read_only)


def create_ipo_database(path: str | Path) -> sqlite3.Connection:
    """Create a NEW IPO database at the latest schema (refuses an existing file). Used by tests."""
    if str(path) != ":memory:" and Path(path).exists():
        raise FileExistsError(f"{path} already exists; use migrate_ipo_database() to upgrade it")
    conn = sqlite3.connect(str(path))
    apply_to_new_connection(conn)
    return _configure(conn, path)
