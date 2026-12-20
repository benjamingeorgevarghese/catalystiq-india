"""Migration runner for the IPO database's own chain (i0001...).

It reuses the main runner's tested machinery unchanged, through imports only:
  * the verified backup, written to the IPO backup folder;
  * the single BEGIN IMMEDIATE transaction with integrity and foreign-key checks;
  * the content fingerprint that proves a failed run changed nothing.

What differs from the main runner:
  * its own registry (IPO_MIGRATIONS);
  * a hard refusal of any file that holds data but is not marked as an IPO database
    (application_id 'IPO1'). This means IPO code can never migrate the main database or
    any other SQLite file.
"""
from __future__ import annotations

import shutil
import sqlite3
import tempfile
from datetime import datetime
from pathlib import Path

from catalystiq.database.migrator import (MigrationError, MigrationReport, _run_in_transaction,
                                          _user_tables, database_fingerprint, make_verified_backup)
from catalystiq.ipo import config

from .migrations import IPO_LATEST_VERSION, IPO_MIGRATIONS


def header_ids(conn: sqlite3.Connection) -> tuple[int, int]:
    """(application_id, user_version) from the SQLite header."""
    return (conn.execute("PRAGMA application_id").fetchone()[0],
            conn.execute("PRAGMA user_version").fetchone()[0])


def _refuse_foreign(conn: sqlite3.Connection, path) -> tuple[int, bool]:
    """Raise unless the database is empty or an IPO database; return (version, has_tables)."""
    app_id, version = header_ids(conn)
    has_tables = bool(_user_tables(conn))
    if (has_tables or version) and app_id != config.IPO_APPLICATION_ID:
        raise MigrationError(f"{path} is not a CatalystIQ IPO database (application_id {app_id:#x}); "
                             f"refusing to change it")
    if version > IPO_LATEST_VERSION:
        raise MigrationError(f"IPO database is at schema v{version}, newer than this code (v{IPO_LATEST_VERSION})")
    return version, has_tables


def apply_to_new_connection(conn: sqlite3.Connection) -> MigrationReport:
    """Bring a brand-new, empty database (a new file or :memory:) to the latest IPO schema. No backup."""
    app_id, version = header_ids(conn)
    if _user_tables(conn) or app_id or version:
        raise MigrationError("apply_to_new_connection is only for brand-new, empty databases")
    previous = conn.isolation_level
    conn.isolation_level = None
    try:
        checks = _run_in_transaction(conn, list(IPO_MIGRATIONS), None)
    finally:
        conn.isolation_level = previous
    return MigrationReport(0, IPO_LATEST_VERSION, [m.name for m in IPO_MIGRATIONS], checks=checks)


def migrate_ipo_database(db_path: str | Path = config.IPO_DB_PATH,
                         backup_dir: str | Path = config.IPO_BACKUP_DIR, *, dry_run: bool = False,
                         create: bool = False, now: datetime | None = None) -> MigrationReport:
    """Upgrade (or, with create=True, create) the IPO database. A verified backup comes first."""
    path, backup_dir = Path(db_path), Path(backup_dir)
    if not path.exists() and not create:
        raise MigrationError(f"{path} does not exist (use --create for a new IPO database)")
    if not path.exists() and dry_run:
        conn = sqlite3.connect(":memory:", isolation_level=None)     # a dry run never creates the file
    else:
        conn = sqlite3.connect(path.resolve().as_uri(), uri=True, isolation_level=None)
    try:
        conn.execute("PRAGMA busy_timeout=5000")
        version, has_tables = _refuse_foreign(conn, path)
        pending = [m for m in IPO_MIGRATIONS if m.version > version]
        if not pending:
            return MigrationReport(version, version, noop=True)
        if dry_run:
            return _dry_run(conn, pending, version, has_tables)
        report = MigrationReport(version, IPO_LATEST_VERSION, [m.name for m in pending])
        pre_path = None
        if has_tables:
            pre_path, report.backup_sha256 = make_verified_backup(conn, backup_dir, version, now)
            report.backup_path = pre_path
        before = database_fingerprint(conn)
        try:
            report.checks = _run_in_transaction(conn, pending, pre_path)
        except BaseException as exc:
            after = database_fingerprint(conn)
            state = "unchanged (verified)" if after == before else "CHANGED - restore from backup!"
            raise MigrationError(f"migration failed and was rolled back; database content {state}: "
                                 f"{type(exc).__name__}: {exc}") from exc
        return report
    finally:
        conn.close()


def _dry_run(conn, pending, version, has_tables) -> MigrationReport:
    tmp = Path(tempfile.mkdtemp(prefix="catalystiq_ipo_dryrun_"))
    try:
        copy_path, pre_path = tmp / "copy.db", tmp / "pre.db"
        for target in (copy_path, pre_path):
            d = sqlite3.connect(str(target))
            conn.backup(d)
            d.close()
        c = sqlite3.connect(copy_path.resolve().as_uri(), uri=True, isolation_level=None)
        try:
            checks = _run_in_transaction(c, pending, pre_path if has_tables else None)
        finally:
            c.close()
        return MigrationReport(version, IPO_LATEST_VERSION, [m.name for m in pending],
                               checks=checks, dry_run=True)
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
