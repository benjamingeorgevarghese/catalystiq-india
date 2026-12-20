"""The IPO database's own migration chain: creation, refusals, backups, rollback."""
from __future__ import annotations

import hashlib
import sqlite3
from datetime import datetime, timezone
from pathlib import Path

import pytest

from catalystiq.database import create_database
from catalystiq.database.migrations import Migration
from catalystiq.database.migrator import MigrationError, database_fingerprint
from catalystiq.ipo import config
from catalystiq.ipo.db import (IPO_LATEST_VERSION, IPO_MIGRATIONS, IpoSchemaError, connect_ipo,
                               create_ipo_database, migrate_ipo_database)
from catalystiq.ipo.db import migrator as ipo_migrator
from catalystiq.ipo.db import migrations as ipo_migrations
from catalystiq.ipo.db.migrations import i0001_watcher, i0002_documents, i0003_extraction_runs
from catalystiq.ipo.docs.pdftext import Page, Reading
from catalystiq.ipo.docs.store import DocsRepository
from catalystiq.ipo.watcher.run import IpoWatcher
from catalystiq.ipo.watcher.store import IpoRepository

from .conftest import Clock, FakeFetcher

NOW = datetime(2026, 12, 16, 4, 0, tzinfo=timezone.utc)


def _new(tmp_path) -> Path:
    db = tmp_path / "ipo.db"
    migrate_ipo_database(db, tmp_path / "backups", create=True, now=NOW)
    return db


def test_chain_is_numbered_and_points_at_real_files():
    assert [m.version for m in IPO_MIGRATIONS] == list(range(1, len(IPO_MIGRATIONS) + 1))
    assert IPO_LATEST_VERSION == IPO_MIGRATIONS[-1].version == 3
    assert [m.name for m in IPO_MIGRATIONS] == ["watcher", "documents", "extraction_runs"]
    for m in IPO_MIGRATIONS:
        assert m.source_file.is_file() and m.source_file.name.startswith(f"i{m.version:04d}_")


def test_application_id_constant_matches_config():
    assert i0001_watcher.APPLICATION_ID == config.IPO_APPLICATION_ID == int.from_bytes(b"IPO1", "big")


def test_create_new_database(tmp_path):
    db = tmp_path / "ipo.db"
    report = migrate_ipo_database(db, tmp_path / "backups", create=True, now=NOW)
    assert (report.from_version, report.to_version, report.applied) == (0, 3, ["watcher", "documents", "extraction_runs"])
    assert report.backup_path is None                      # nothing to back up in a new file
    assert ("integrity_check", "ok") in report.checks and ("foreign_key_check", "ok") in report.checks
    conn = sqlite3.connect(db)
    assert conn.execute("PRAGMA application_id").fetchone()[0] == config.IPO_APPLICATION_ID
    assert conn.execute("PRAGMA user_version").fetchone()[0] == 3
    rows = conn.execute("SELECT version, name, checksum FROM schema_migrations ORDER BY version").fetchall()
    assert rows == [(1, "watcher", hashlib.sha256(Path(i0001_watcher.__file__).read_bytes()).hexdigest()),
                    (2, "documents", hashlib.sha256(Path(i0002_documents.__file__).read_bytes()).hexdigest()),
                    (3, "extraction_runs",
                     hashlib.sha256(Path(i0003_extraction_runs.__file__).read_bytes()).hexdigest())]
    conn.close()


def test_missing_file_needs_create(tmp_path):
    with pytest.raises(MigrationError, match="does not exist"):
        migrate_ipo_database(tmp_path / "ipo.db", tmp_path / "b")
    assert not (tmp_path / "ipo.db").exists()


def test_dry_run_never_creates_the_file(tmp_path):
    report = migrate_ipo_database(tmp_path / "ipo.db", tmp_path / "b", create=True, dry_run=True)
    assert report.dry_run and report.to_version == 3 and ("integrity_check", "ok") in report.checks
    assert not (tmp_path / "ipo.db").exists()


def test_second_run_is_a_noop(tmp_path):
    db = _new(tmp_path)
    before = db.read_bytes()
    report = migrate_ipo_database(db, tmp_path / "backups", now=NOW)
    assert report.noop and report.to_version == 3
    assert db.read_bytes() == before
    assert not (tmp_path / "backups").exists()


def test_refuses_the_main_catalystiq_database(tmp_path):
    main = tmp_path / "catalystiq.db"
    create_database(main).close()
    before = main.read_bytes()
    with pytest.raises(MigrationError, match="not a CatalystIQ IPO database"):
        migrate_ipo_database(main, tmp_path / "b", create=True)
    with pytest.raises(MigrationError, match="not a CatalystIQ IPO database"):
        migrate_ipo_database(main, tmp_path / "b", dry_run=True)
    assert main.read_bytes() == before


def test_refuses_any_unmarked_database_with_data(tmp_path):
    other = tmp_path / "other.db"
    conn = sqlite3.connect(other)
    conn.execute("CREATE TABLE notes (x)")
    conn.commit()
    conn.close()
    with pytest.raises(MigrationError, match="not a CatalystIQ IPO database"):
        migrate_ipo_database(other, tmp_path / "b", create=True)


def test_refuses_a_newer_schema(tmp_path):
    db = _new(tmp_path)
    conn = sqlite3.connect(db)
    conn.execute("PRAGMA user_version=99")
    conn.close()
    with pytest.raises(MigrationError, match="newer than this code"):
        migrate_ipo_database(db, tmp_path / "b")


def _failing_next(tmp_path, monkeypatch):
    def up(conn):
        conn.execute("CREATE TABLE ipo_half_done (x)")
        raise RuntimeError("boom in v4")

    fake = Migration(4, "broken", up, None, Path(i0001_watcher.__file__))
    monkeypatch.setattr(ipo_migrator, "IPO_MIGRATIONS", [*IPO_MIGRATIONS, fake])
    monkeypatch.setattr(ipo_migrator, "IPO_LATEST_VERSION", 4)


def test_failed_upgrade_rolls_back_and_leaves_a_verified_backup(tmp_path, monkeypatch):
    db = _new(tmp_path)
    before = database_fingerprint(db)
    _failing_next(tmp_path, monkeypatch)
    with pytest.raises(MigrationError, match=r"unchanged \(verified\).*boom in v4"):
        migrate_ipo_database(db, tmp_path / "backups", now=NOW)
    assert database_fingerprint(db) == before
    conn = sqlite3.connect(db)
    assert conn.execute("PRAGMA user_version").fetchone()[0] == 3
    assert conn.execute("SELECT count(*) FROM sqlite_master WHERE name='ipo_half_done'").fetchone()[0] == 0
    conn.close()
    backups = sorted((tmp_path / "backups").glob("*.db"))
    assert len(backups) == 1
    sidecar = backups[0].with_name(backups[0].name + ".sha256")
    assert hashlib.sha256(backups[0].read_bytes()).hexdigest() in sidecar.read_text()
    assert database_fingerprint(backups[0]) == before


def test_connect_ipo_refuses_missing_foreign_and_outdated_files(tmp_path):
    with pytest.raises(IpoSchemaError, match="does not exist"):
        connect_ipo(tmp_path / "missing.db")
    assert not (tmp_path / "missing.db").exists()

    main = tmp_path / "catalystiq.db"
    create_database(main).close()
    with pytest.raises(IpoSchemaError, match="not a CatalystIQ IPO database"):
        connect_ipo(main)
    with pytest.raises(IpoSchemaError, match="not a CatalystIQ IPO database"):
        connect_ipo(main, read_only=True)

    db = _new(tmp_path)
    conn = sqlite3.connect(db)
    conn.execute("PRAGMA user_version=0")
    conn.close()
    with pytest.raises(IpoSchemaError, match="code requires v3"):
        connect_ipo(db)


def test_connect_ipo_opens_a_current_database(tmp_path):
    db = _new(tmp_path)
    conn = connect_ipo(db)
    assert conn.execute("PRAGMA foreign_keys").fetchone()[0] == 1
    assert conn.execute("PRAGMA journal_mode").fetchone()[0] == "wal"
    conn.close()
    ro = connect_ipo(db, read_only=True)
    with pytest.raises(sqlite3.OperationalError, match="readonly"):
        ro.execute("INSERT INTO ipo_quality_flags (flag) VALUES ('x')")
    ro.close()


def test_create_ipo_database_refuses_an_existing_file(tmp_path):
    db = _new(tmp_path)
    with pytest.raises(FileExistsError):
        create_ipo_database(db)


def test_apply_to_new_connection_refuses_a_used_database():
    conn = sqlite3.connect(":memory:")
    conn.execute("CREATE TABLE t (x)")
    with pytest.raises(MigrationError, match="brand-new"):
        ipo_migrator.apply_to_new_connection(conn)


# ---------------------------------------------------------------- i0002: upgrading an existing v1 database

def _v1_with_data(tmp_path, monkeypatch, real_feeds) -> Path:
    """A database exactly as the real one was before I2: schema v1, holding real watcher data."""
    db = tmp_path / "ipo.db"
    with monkeypatch.context() as m:
        m.setattr(ipo_migrator, "IPO_MIGRATIONS", IPO_MIGRATIONS[:1])
        m.setattr(ipo_migrator, "IPO_LATEST_VERSION", 1)
        migrate_ipo_database(db, tmp_path / "backups", create=True, now=NOW)
    conn = sqlite3.connect(db)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys=ON")
    IpoWatcher(FakeFetcher(real_feeds), IpoRepository(conn), now=Clock()).run()
    conn.close()
    return db


def _dump(db: Path, tables) -> dict:
    conn = sqlite3.connect(db)
    out = {t: conn.execute(f"SELECT * FROM {t} ORDER BY rowid").fetchall() for t in tables}
    conn.close()
    return out


def test_upgrading_a_v1_database_keeps_every_row_and_takes_a_verified_backup(tmp_path, monkeypatch, real_feeds):
    db = _v1_with_data(tmp_path, monkeypatch, real_feeds)
    before = _dump(db, i0002_documents.I0001_TABLES)
    assert sum(len(rows) for rows in before.values()) > 100
    report = migrate_ipo_database(db, tmp_path / "backups", now=NOW)
    assert (report.from_version, report.to_version, report.applied) == (1, 3, ["documents", "extraction_runs"])
    assert ("i0002 existing rows", "11 tables unchanged") in report.checks
    assert ("i0003 existing rows", "11 tables unchanged") in report.checks     # the backup is at v1
    assert report.backup_path and report.backup_path.exists()
    assert _dump(db, i0002_documents.I0001_TABLES) == before
    assert _dump(report.backup_path, i0002_documents.I0001_TABLES) == before
    conn = connect_ipo(db, read_only=True)                       # the current code opens it
    assert conn.execute("SELECT count(*) FROM ipo_documents").fetchone()[0] == 17
    conn.close()


def test_an_upgraded_database_has_the_same_schema_as_a_new_one(tmp_path, monkeypatch, real_feeds):
    upgraded = _v1_with_data(tmp_path, monkeypatch, real_feeds)
    migrate_ipo_database(upgraded, tmp_path / "backups", now=NOW)
    fresh = tmp_path / "fresh.db"
    migrate_ipo_database(fresh, tmp_path / "b2", create=True, now=NOW)

    def schema(path):
        conn = sqlite3.connect(path)
        rows = conn.execute("SELECT type, name, sql FROM sqlite_master WHERE name NOT LIKE 'sqlite_%' "
                            "ORDER BY type, name").fetchall()
        ids = (conn.execute("PRAGMA application_id").fetchone()[0], conn.execute("PRAGMA user_version").fetchone()[0])
        conn.close()
        return rows, ids

    assert schema(upgraded) == schema(fresh)


def test_the_registry_s_i0001_checks_still_catch_a_missing_trigger(ipo_db):
    i0001_check = IPO_MIGRATIONS[0].verify
    assert i0001_check is ipo_migrations._verify_i0001
    assert ("i0001 triggers", "26 installed") in i0001_check(ipo_db, False)
    ipo_db.execute("DROP TRIGGER ipo_feed_items_no_delete")
    with pytest.raises(RuntimeError, match="expected 26 triggers, found 25"):
        i0001_check(ipo_db, False)


def test_i0002_checks_catch_a_missing_trigger_or_data_in_its_new_tables(ipo_db):
    assert ("i0002 triggers", "19 installed") in i0002_documents.verify(ipo_db, False)
    ipo_db.execute("DROP TRIGGER ipo_facts_verified_quote")
    with pytest.raises(RuntimeError, match="ipo_facts_verified_quote"):
        i0002_documents.verify(ipo_db, False)


def test_i0002_checks_catch_changed_rows_in_the_existing_tables(tmp_path, monkeypatch, real_feeds):
    db = _v1_with_data(tmp_path, monkeypatch, real_feeds)
    pre = tmp_path / "pre.db"
    src, dst = sqlite3.connect(db), sqlite3.connect(pre)
    src.backup(dst)
    src.close()
    dst.close()
    conn = sqlite3.connect(db, isolation_level=None)
    i0002_documents.up(conn)
    conn.execute("ATTACH DATABASE ? AS pre", (str(pre),))
    assert ("i0002 existing rows", "11 tables unchanged") in i0002_documents.verify(conn, True)
    conn.execute("DROP TRIGGER ipo_quality_flags_no_delete")
    conn.execute("DELETE FROM main.ipo_quality_flags")
    with pytest.raises(RuntimeError, match="ipo_quality_flags differs from the backup"):
        i0002_documents.verify(conn, True)
    conn.close()


# ---------------------------------------------------------------- i0003: upgrading an existing v2 database

def _v2_with_data(tmp_path, monkeypatch, real_feeds) -> Path:
    """A database as the real one was before step B: schema v2, watcher data and a stored, read document."""
    db = tmp_path / "ipo.db"
    with monkeypatch.context() as m:
        m.setattr(ipo_migrator, "IPO_MIGRATIONS", IPO_MIGRATIONS[:2])
        m.setattr(ipo_migrator, "IPO_LATEST_VERSION", 2)
        migrate_ipo_database(db, tmp_path / "backups", create=True, now=NOW)
    conn = sqlite3.connect(db)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys=ON")
    IpoWatcher(FakeFetcher(real_feeds), IpoRepository(conn), now=Clock()).run()
    repo = DocsRepository(conn)
    url = conn.execute("SELECT url FROM ipo_documents WHERE id = 7").fetchone()[0]
    download_id = repo.begin_download(7, url, NOW)
    file_id = repo.add_file("d" * 64, 1000, "pdf", NOW)
    repo.finish_download(download_id, NOW, file_id=file_id, http_status=200, size=1000)
    repo.add_reading(file_id, Reading("text", (Page(1, None, "OFFER PRICE: `222 PER EQUITY SHARE"),)), NOW)
    conn.commit()
    conn.close()
    return db


def test_upgrading_a_v2_database_keeps_every_row_and_takes_a_verified_backup(tmp_path, monkeypatch, real_feeds):
    db = _v2_with_data(tmp_path, monkeypatch, real_feeds)
    before = _dump(db, i0003_extraction_runs.EARLIER_TABLES)
    assert len(before["ipo_pages"]) == 1 and len(before["ipo_feed_items"]) > 10
    report = migrate_ipo_database(db, tmp_path / "backups", now=NOW)
    assert (report.from_version, report.to_version, report.applied) == (2, 3, ["extraction_runs"])
    assert ("i0003 existing rows", "17 tables unchanged") in report.checks
    assert ("i0003 triggers", "4 installed") in report.checks
    assert _dump(db, i0003_extraction_runs.EARLIER_TABLES) == before
    assert _dump(report.backup_path, i0003_extraction_runs.EARLIER_TABLES) == before
    conn = connect_ipo(db, read_only=True)
    assert conn.execute("SELECT count(*) FROM ipo_extraction_runs").fetchone()[0] == 0
    conn.close()


def test_a_v2_database_upgraded_to_v3_has_the_same_schema_as_a_new_one(tmp_path, monkeypatch, real_feeds):
    upgraded = _v2_with_data(tmp_path, monkeypatch, real_feeds)
    migrate_ipo_database(upgraded, tmp_path / "backups", now=NOW)
    fresh = tmp_path / "fresh.db"
    migrate_ipo_database(fresh, tmp_path / "b2", create=True, now=NOW)

    def schema(path):
        conn = sqlite3.connect(path)
        rows = conn.execute("SELECT type, name, sql FROM sqlite_master WHERE name NOT LIKE 'sqlite_%' "
                            "ORDER BY type, name").fetchall()
        conn.close()
        return rows

    assert schema(upgraded) == schema(fresh)


def test_i0003_checks_catch_a_missing_trigger_and_rules_facts_without_runs(ipo_db):
    assert ("i0003 triggers", "4 installed") in i0003_extraction_runs.verify(ipo_db, False)
    ipo_db.execute("DROP TRIGGER ipo_facts_rules_need_a_run")
    with pytest.raises(RuntimeError, match="ipo_facts_rules_need_a_run"):
        i0003_extraction_runs.verify(ipo_db, False)


def test_i0003_checks_catch_changed_rows_in_the_existing_tables(tmp_path, monkeypatch, real_feeds):
    db = _v2_with_data(tmp_path, monkeypatch, real_feeds)
    pre = tmp_path / "pre.db"
    src, dst = sqlite3.connect(db), sqlite3.connect(pre)
    src.backup(dst)
    src.close()
    dst.close()
    conn = sqlite3.connect(db, isolation_level=None)
    i0003_extraction_runs.up(conn)
    conn.execute("ATTACH DATABASE ? AS pre", (str(pre),))
    assert ("i0003 existing rows", "17 tables unchanged") in i0003_extraction_runs.verify(conn, True)
    conn.execute("DROP TRIGGER ipo_pages_no_update")
    conn.execute("UPDATE main.ipo_pages SET text = 'changed'")
    with pytest.raises(RuntimeError, match="ipo_pages differs from the backup"):
        i0003_extraction_runs.verify(conn, True)
    conn.close()
