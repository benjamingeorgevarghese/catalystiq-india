"""Safe, versioned SQLite migration runner.

Guarantees (each covered by tests/test_migrations.py):
  * A verified backup (SQLite backup API; integrity_check, per-table row
    counts and a full content fingerprint compared; SHA-256 written to a
    sidecar; file made read-only) exists BEFORE anything is changed.
  * All pending migrations run in ONE `BEGIN IMMEDIATE` transaction. Any
    exception, including a failed preservation check, rolls everything back,
    and the runner re-checks that the database content is unchanged.
  * Preservation checks run against the attached backup (`pre`) before COMMIT.
  * Nothing migrates implicitly: only `migrate_database()` (CLI `migrate`)
    changes a schema; `connect()` refuses an out-of-date database.
  * `dry_run` applies the migrations to a throw-away copy and reports.
"""
from __future__ import annotations

import hashlib
import os
import shutil
import sqlite3
import tempfile
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path

from .migrations import LATEST_VERSION, MIGRATIONS
from .migrations import m0001_baseline

SCHEMA_MIGRATIONS_DDL = """CREATE TABLE IF NOT EXISTS schema_migrations (
    version INTEGER PRIMARY KEY, name TEXT NOT NULL, checksum TEXT NOT NULL, applied_at TEXT NOT NULL)"""


class MigrationError(Exception):
    """A migration was refused or failed; the database was left unchanged."""


@dataclass
class MigrationReport:
    from_version: int
    to_version: int
    applied: list[str] = field(default_factory=list)
    backup_path: Path | None = None
    backup_sha256: str | None = None
    checks: list[tuple[str, str]] = field(default_factory=list)
    dry_run: bool = False
    noop: bool = False


def _user_tables(conn) -> list[str]:
    return [r[0] for r in conn.execute(
        "SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%' ORDER BY name")]


def database_fingerprint(path_or_conn) -> str:
    """SHA-256 over the logical content (every row of every user table) + user_version."""
    own = not isinstance(path_or_conn, sqlite3.Connection)
    conn = (sqlite3.connect(Path(path_or_conn).resolve().as_uri() + "?mode=ro", uri=True)
            if own else path_or_conn)
    try:
        h = hashlib.sha256()
        h.update(f"user_version={conn.execute('PRAGMA user_version').fetchone()[0]}\n".encode())
        for t in _user_tables(conn):
            h.update(f"TABLE {t}\n".encode())
            for row in conn.execute(f"SELECT * FROM {t} ORDER BY rowid"):
                h.update(repr(row).encode() + b"\n")
        return h.hexdigest()
    finally:
        if own:
            conn.close()


def file_sha256(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def _counts(conn) -> dict[str, int]:
    return {t: conn.execute(f"SELECT count(*) FROM {t}").fetchone()[0] for t in _user_tables(conn)}


def make_verified_backup(src: sqlite3.Connection, backup_dir: Path, from_version: int,
                         now: datetime | None = None) -> tuple[Path, str]:
    """Back up `src` into backup_dir; verify thoroughly; return (path, sha256)."""
    now = now or datetime.now(timezone.utc)
    backup_dir.mkdir(parents=True, exist_ok=True)
    dest = backup_dir / f"catalystiq_pre_v{from_version}_{now.strftime('%Y%m%dT%H%M%S')}Z.db"
    if dest.exists():
        raise MigrationError(f"backup target already exists: {dest}")
    d = sqlite3.connect(str(dest))
    try:
        src.backup(d)
        # A WAL-mode copy grows -wal/-shm sidecars whenever it is opened (even read-only, e.g. by the
        # ATTACH used for preservation checks). Store backups as a single self-contained file.
        d.execute("PRAGMA journal_mode=DELETE")
    finally:
        d.close()
    check = sqlite3.connect(dest.resolve().as_uri() + "?mode=ro", uri=True)
    try:
        integrity = check.execute("PRAGMA integrity_check").fetchone()[0]
        if integrity != "ok":
            raise MigrationError(f"backup failed integrity_check: {integrity}")
        if _counts(check) != _counts(src):
            raise MigrationError("backup row counts differ from the source database")
        if database_fingerprint(check) != database_fingerprint(src):
            raise MigrationError("backup content fingerprint differs from the source database")
    except BaseException:
        check.close()
        dest.unlink(missing_ok=True)
        raise
    check.close()
    digest = file_sha256(dest)
    sidecar = dest.with_name(dest.name + ".sha256")
    sidecar.write_text(f"{digest}  {dest.name}\n")
    os.chmod(dest, 0o444)
    os.chmod(sidecar, 0o444)
    return dest, digest


def _run_in_transaction(conn: sqlite3.Connection, pending, pre_path: Path | None) -> list[tuple[str, str]]:
    """Apply `pending` atomically. `conn` must be in autocommit mode (isolation_level=None)."""
    conn.execute("PRAGMA foreign_keys=OFF")          # required for table rebuilds; cannot change in a txn
    if pre_path is not None:
        conn.execute("ATTACH DATABASE ? AS pre", (pre_path.resolve().as_uri() + "?mode=ro",))
    checks: list[tuple[str, str]] = []
    conn.execute("BEGIN IMMEDIATE")
    try:
        conn.execute(SCHEMA_MIGRATIONS_DDL)
        for m in pending:
            m.up(conn)
            conn.execute("INSERT INTO schema_migrations VALUES (?,?,?,?)",
                         (m.version, m.name, hashlib.sha256(m.source_file.read_bytes()).hexdigest(),
                          datetime.now(timezone.utc).isoformat(timespec="microseconds")))
        for m in pending:
            if m.verify:
                checks += m.verify(conn, pre_path is not None)
        fk = conn.execute("PRAGMA foreign_key_check").fetchall()
        if fk:
            raise MigrationError(f"foreign_key_check found {len(fk)} violation(s): {fk[:3]}")
        checks.append(("foreign_key_check", "ok"))
        integrity = conn.execute("PRAGMA integrity_check").fetchone()[0]
        if integrity != "ok":
            raise MigrationError(f"integrity_check: {integrity}")
        checks.append(("integrity_check", "ok"))
        conn.execute(f"PRAGMA user_version={pending[-1].version}")
        conn.execute("COMMIT")
    except BaseException:
        if conn.in_transaction:
            conn.execute("ROLLBACK")
        raise
    finally:
        if pre_path is not None:
            conn.execute("DETACH DATABASE pre")
        conn.execute("PRAGMA foreign_keys=ON")
    return checks


def apply_to_connection(conn: sqlite3.Connection) -> MigrationReport:
    """Migrate an open connection with no backup (fresh/in-memory databases only)."""
    version = conn.execute("PRAGMA user_version").fetchone()[0]
    if _user_tables(conn):
        raise MigrationError("apply_to_connection is only for empty databases; use migrate_database()")
    pending = [m for m in MIGRATIONS if m.version > version]
    previous = conn.isolation_level
    conn.isolation_level = None
    try:
        checks = _run_in_transaction(conn, pending, None)
    finally:
        conn.isolation_level = previous
    return MigrationReport(version, LATEST_VERSION, [m.name for m in pending], checks=checks)


def migrate_database(db_path: str | Path, backup_dir: str | Path, *, dry_run: bool = False,
                     create: bool = False, now: datetime | None = None) -> MigrationReport:
    path, backup_dir = Path(db_path), Path(backup_dir)
    if not path.exists():
        if not create:
            raise MigrationError(f"{path} does not exist (use create=True / --create for a new database)")
    conn = sqlite3.connect(path.resolve().as_uri(), uri=True, isolation_level=None)
    try:
        conn.execute("PRAGMA busy_timeout=5000")
        if app_id := conn.execute("PRAGMA application_id").fetchone()[0]:   # the main DB never sets one
            raise MigrationError(f"{path} belongs to another application (application_id {app_id:#x}); "
                                 f"refusing to change it")
        version = conn.execute("PRAGMA user_version").fetchone()[0]
        if version > LATEST_VERSION:
            raise MigrationError(f"database is at schema v{version}, newer than this code (v{LATEST_VERSION})")
        pending = [m for m in MIGRATIONS if m.version > version]
        if not pending:
            return MigrationReport(version, version, noop=True)
        has_tables = bool(_user_tables(conn))
        if version == 0 and has_tables:
            got = {k: v for k, v in m0001_baseline.structure(conn).items()}
            if got != m0001_baseline.expected_structure():
                raise MigrationError("database is unmanaged (user_version 0) and does not match the known "
                                     "Step-1 baseline schema; refusing to migrate it")
        if dry_run:
            return _dry_run(conn, pending, version, has_tables)
        report = MigrationReport(version, LATEST_VERSION, [m.name for m in pending])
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
    tmp = Path(tempfile.mkdtemp(prefix="catalystiq_dryrun_"))
    try:
        copy_path = tmp / "copy.db"
        pre_path = tmp / "pre.db"
        for target in (copy_path, pre_path):
            d = sqlite3.connect(str(target))
            conn.backup(d)
            d.close()
        c = sqlite3.connect(copy_path.resolve().as_uri(), uri=True, isolation_level=None)   # uri: ATTACH needs it
        try:
            checks = _run_in_transaction(c, pending, pre_path if has_tables else None)
        finally:
            c.close()
        return MigrationReport(version, LATEST_VERSION, [m.name for m in pending], checks=checks, dry_run=True)
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
