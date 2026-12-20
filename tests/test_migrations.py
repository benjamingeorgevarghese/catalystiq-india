"""Migration runner: preservation, safety, rollback, refusal cases."""
import dataclasses
import json
import os
import shutil
import sqlite3
import stat
from pathlib import Path

import pytest

from catalystiq.database import SchemaVersionError, connect, create_database
from catalystiq.database import migrator
from catalystiq.database.migrations import LATEST_VERSION, m0002_core_v2
from catalystiq.database.migrator import MigrationError, database_fingerprint, file_sha256, migrate_database
from tests.helpers import V0_ITEMS, make_v0_db, rows

REAL_223 = Path(__file__).resolve().parent.parent / "data" / "backups" / "announcements_223_post_step1_20261123.db"


@pytest.fixture
def v0(tmp_path):
    return make_v0_db(tmp_path / "v0.db"), tmp_path / "backups"


def old_rows(path):
    return {r["id"]: dict(r) for r in rows(path, "SELECT * FROM announcements ORDER BY id")}


# ---------------------------------------------------------------- fresh / upgrade
def test_fresh_database_reaches_latest_with_all_tables():
    conn = create_database(":memory:")
    assert conn.execute("PRAGMA user_version").fetchone()[0] == LATEST_VERSION
    tables = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    assert {"announcements", "fetch_log", "announcement_sources", "announcement_quality_flags",
            "announcement_processing", "schema_migrations"} <= tables
    assert [r[0] for r in conn.execute("SELECT version FROM schema_migrations ORDER BY version")] == [1, 2, 3]


def test_upgrade_preserves_ids_keys_and_every_source_field(v0):
    path, bdir = v0
    before = old_rows(path)
    fetch_before = [tuple(r) for r in rows(path, "SELECT * FROM fetch_log ORDER BY id")]
    report = migrate_database(path, bdir)
    assert report.from_version == 0 and report.to_version == LATEST_VERSION and not report.noop
    after = {r["id"]: dict(r) for r in rows(path, "SELECT * FROM announcements ORDER BY id")}
    assert sorted(after) == sorted(before)                                   # ids incl. gaps
    for i, old in before.items():
        new = after[i]
        assert new["dedup_key"] == old["dedup_key"] and new["dedup_version"] == 1
        assert new["title_raw"] == old["company_name"]
        for col in ("description", "link", "published_at_raw", "raw_item", "source_feed", "category", "published_at"):
            assert new[col] == old[col], col
        assert new["first_seen_at"] == old["fetched_at"] == new["last_seen_at"]
        assert new["feed_symbol"] is None and new["parser_version"] == 2
    # original fetch_log rows: every ORIGINAL column unchanged
    fetch_after = [tuple(r)[:10] for r in rows(path, "SELECT * FROM fetch_log ORDER BY id")]
    assert fetch_after == [t[:10] for t in fetch_before]
    assert len(report.checks) > 15 and all(res.startswith("ok") for _, res in report.checks)


def test_derived_columns_and_precision_backfilled_from_raw(v0):
    path, bdir = v0
    migrate_database(path, bdir)
    by_title = {r["title_raw"]: r for r in rows(path, "SELECT * FROM announcements")}
    ca = by_title["Interarch Building Solutions Limited - Ex-Date: 30-Nov-2026"]
    assert ca["company_name_clean"] == "Interarch Building Solutions Limited"
    assert json.loads(ca["title_attributes_json"]) == [["Ex-Date", "30-Nov-2026"]]
    assert json.loads(ca["attributes_json"])[:2] == [["SERIES", "EQ"], ["PURPOSE", "FACE VALUE SPLIT"]]
    assert by_title["Teamlease Services Limited"]["published_precision"] == "minute"
    assert by_title["Teamlease Services Limited"]["published_at"] == "2026-11-20T18:34+05:30"
    assert by_title["Fusion CX Limited"]["published_precision"] is None
    assert by_title["Fusion CX Limited"]["published_at"] is None and by_title["Fusion CX Limited"]["published_at_raw"] is None
    assert by_title["Zeta Limited"]["published_at"] is None and by_title["Zeta Limited"]["published_at_raw"] == "sometime on Monday"


def test_first_seen_fetch_link_only_on_unique_exact_match(v0):
    path, bdir = v0
    migrate_database(path, bdir)
    by_title = {r["title_raw"]: r for r in rows(path, "SELECT * FROM announcements")}
    assert by_title["Alpha Industries Limited"]["first_seen_fetch_id"] == 1
    assert by_title["Zeta Limited"]["first_seen_fetch_id"] == 8
    assert by_title["Karma Energy Limited"]["first_seen_fetch_id"] is None      # ambiguous -> NULL, not guessed


def test_quality_flags_and_lower_bound_backfilled_without_touching_timestamps(v0):
    path, bdir = v0
    before = old_rows(path)
    migrate_database(path, bdir)
    flags = {}
    for r in rows(path, "SELECT a.title_raw t, f.flag, f.severity, f.detail_json d FROM announcement_quality_flags f "
                        "JOIN announcements a ON a.id=f.announcement_id"):
        flags.setdefault(r["t"], {})[r["flag"]] = r
    assert all("last_seen_lower_bound" in f for f in flags.values()) and len(flags) == len(V0_ITEMS)
    assert "ts_missing" in flags["Fusion CX Limited"]
    assert "ts_unparseable" in flags["Zeta Limited"]
    assert "ts_midnight_exact" in flags["Revoke of Temporary Suspension"]
    assert "link_missing" in flags["UTI Annual Interval Fund - I"]
    assert "title_has_suffix" in flags["Interarch Building Solutions Limited - Ex-Date: 30-Nov-2026"]
    d = json.loads(flags["Karma Energy Limited"]["ts_filename_12h_discrepancy"]["d"])
    assert d["delta_seconds"] == 43174 and "UNVERIFIED" in d["note"]
    assert "ts_filename_12h_discrepancy" not in flags["Alpha Industries Limited"]
    # the flagged item's source timestamp is untouched
    karma = [r for r in rows(path, "SELECT * FROM announcements") if r["title_raw"] == "Karma Energy Limited"][0]
    old = [o for o in before.values() if o["company_name"] == "Karma Energy Limited"][0]
    assert karma["published_at"] == old["published_at"] == "2026-11-21T14:04:23+05:30"


def test_sources_one_verified_row_per_announcement(v0):
    path, bdir = v0
    migrate_database(path, bdir)
    src = rows(path, "SELECT s.*, a.source_feed, a.first_seen_at af FROM announcement_sources s "
                     "JOIN announcements a ON a.id=s.announcement_id")
    assert len(src) == len(V0_ITEMS)
    assert all(r["feed_name"] == r["source_feed"] and r["first_seen_at"] == r["last_seen_at"] == r["af"] for r in src)


# ---------------------------------------------------------------- backups
def test_backup_is_verified_readonly_with_sha256_sidecar(v0):
    path, bdir = v0
    fp_before = database_fingerprint(path)
    report = migrate_database(path, bdir)
    b = report.backup_path
    assert b.exists() and database_fingerprint(b) == fp_before                 # backup == pre-migration content
    assert report.backup_sha256 == file_sha256(b)
    assert (b.with_name(b.name + ".sha256")).read_text().split()[0] == report.backup_sha256
    assert not (os.stat(b).st_mode & stat.S_IWUSR)                             # read-only
    assert sqlite3.connect(str(b)).execute("PRAGMA integrity_check").fetchone()[0] == "ok"


# ---------------------------------------------------------------- idempotence / dry run
def test_rerun_is_noop_and_makes_no_new_backup(v0):
    path, bdir = v0
    migrate_database(path, bdir)
    n = len(list(bdir.glob("*.db")))
    fp = database_fingerprint(path)
    r = migrate_database(path, bdir)
    assert r.noop and len(list(bdir.glob("*.db"))) == n and database_fingerprint(path) == fp


def test_dry_run_changes_nothing_and_writes_no_backup(v0):
    path, bdir = v0
    fp, digest = database_fingerprint(path), file_sha256(path)
    r = migrate_database(path, bdir, dry_run=True)
    assert r.dry_run and r.checks and not bdir.exists()
    assert database_fingerprint(path) == fp and file_sha256(path) == digest


# ---------------------------------------------------------------- refusals
def test_unmanaged_database_is_refused_and_untouched(tmp_path):
    p = tmp_path / "odd.db"
    c = sqlite3.connect(str(p)); c.execute("CREATE TABLE announcements (id INTEGER, junk TEXT)")
    c.execute("INSERT INTO announcements VALUES (1,'x')"); c.commit(); c.close()
    fp = database_fingerprint(p)
    with pytest.raises(MigrationError, match="unmanaged"):
        migrate_database(p, tmp_path / "b")
    assert database_fingerprint(p) == fp


def test_newer_schema_is_refused(v0):
    path, bdir = v0
    c = sqlite3.connect(str(path)); c.execute("PRAGMA user_version=99"); c.close()
    with pytest.raises(MigrationError, match="newer than this code"):
        migrate_database(path, bdir)


def test_missing_file_requires_create(tmp_path):
    with pytest.raises(MigrationError, match="does not exist"):
        migrate_database(tmp_path / "nope.db", tmp_path / "b")
    assert not (tmp_path / "nope.db").exists()
    r = migrate_database(tmp_path / "new.db", tmp_path / "b", create=True)
    assert r.to_version == LATEST_VERSION and r.backup_path is None


def test_connect_refuses_old_or_missing_database_without_creating_files(v0, tmp_path):
    path, _ = v0
    with pytest.raises(SchemaVersionError, match="schema v0"):
        connect(path)
    with pytest.raises(SchemaVersionError, match="does not exist"):
        connect(tmp_path / "ghost.db")
    assert not (tmp_path / "ghost.db").exists()


# ---------------------------------------------------------------- rollback
def _assert_untouched(path, fp, user_version=0):
    assert database_fingerprint(path) == fp
    c = sqlite3.connect(str(path))
    assert c.execute("PRAGMA user_version").fetchone()[0] == user_version
    names = {r[0] for r in c.execute("SELECT name FROM sqlite_master")}
    assert "schema_migrations" not in names and "announcement_sources" not in names and "announcements_new" not in names
    assert "company_name" in [r[1] for r in c.execute("PRAGMA table_info(announcements)")]


def test_injected_failure_mid_migration_rolls_back_completely(v0, monkeypatch):
    path, bdir = v0
    fp = database_fingerprint(path)

    def boom(conn):
        raise RuntimeError("injected failure after the table rebuild")
    monkeypatch.setattr(m0002_core_v2, "create_provenance_and_flags", boom)
    with pytest.raises(MigrationError, match=r"rolled back; database content unchanged \(verified\)"):
        migrate_database(path, bdir)
    _assert_untouched(path, fp)
    assert len(list(bdir.glob("*.db"))) == 1                                   # the pre-migration backup was kept


@pytest.mark.parametrize("sql, caught_by", [
    ("UPDATE announcements SET description='TAMPERED' WHERE id=13", "dedup_key recomputes"),   # part of the key
    ("UPDATE announcements SET raw_item=raw_item||' ' WHERE id=13", "raw_item -> raw_item identical"),
    ("UPDATE announcements SET source_feed='Other_Feed' WHERE id=13", "source_feed -> source_feed identical"),
    ("UPDATE announcements SET first_seen_at='2020-01-01T00:00:00.000000+00:00' WHERE id=13",
     "fetched_at -> first_seen_at identical"),
    # since m0003, the identity-key table's CHECK (length 64) may reject the bad key before 0002's check runs
    ("UPDATE announcements SET dedup_key='deadbeef' WHERE id=13", r"(dedup_key|length\(key\) = 64)"),
    ("DELETE FROM announcements WHERE id=13", "announcement count equals pre-migration"),
])
def test_failed_preservation_check_rolls_back(v0, monkeypatch, sql, caught_by):
    """A migration that silently altered/dropped source data must be caught by verification."""
    path, bdir = v0
    fp = database_fingerprint(path)
    original = m0002_core_v2.rebuild_announcements

    def corrupting(conn):
        original(conn)
        conn.execute(sql)                                        # triggers don't exist yet at this point
    monkeypatch.setattr(m0002_core_v2, "rebuild_announcements", corrupting)
    with pytest.raises(MigrationError, match=f"unchanged \\(verified\\).*{caught_by}"):
        migrate_database(path, bdir)
    _assert_untouched(path, fp)


def test_unreproducible_history_aborts(v0, monkeypatch):
    path, bdir = v0
    c = sqlite3.connect(str(path)); c.execute("UPDATE announcements SET category='Edited' WHERE id=13"); c.commit(); c.close()
    fp = database_fingerprint(path)
    with pytest.raises(MigrationError, match="re-derived category"):
        migrate_database(path, bdir)
    _assert_untouched(path, fp)


def test_backup_verification_failure_aborts_before_any_change(v0, monkeypatch):
    path, bdir = v0
    fp = database_fingerprint(path)
    calls = iter([{"announcements": 1}, {"announcements": 2}])
    monkeypatch.setattr(migrator, "_counts", lambda conn: next(calls))
    with pytest.raises(MigrationError, match="row counts differ"):
        migrate_database(path, bdir)
    _assert_untouched(path, fp)
    assert not list(bdir.glob("*.db"))                                         # bad backup discarded


# ---------------------------------------------------------------- reopen + real data
def test_database_reopens_cleanly_after_migration(v0):
    path, bdir = v0
    migrate_database(path, bdir)
    conn = connect(path)
    assert conn.execute("PRAGMA integrity_check").fetchone()[0] == "ok"
    assert conn.execute("PRAGMA foreign_key_check").fetchall() == []
    assert conn.execute("SELECT count(*) FROM announcements").fetchone()[0] == len(V0_ITEMS)
    conn.close()


@pytest.mark.skipif(not REAL_223.exists(), reason="local 223-row backup not present (not in git)")
def test_real_223_row_database_migrates_losslessly(tmp_path):
    copy = tmp_path / "real.db"
    shutil.copy(REAL_223, copy)                                                # the original is never touched
    os.chmod(copy, 0o644)                                                      # the source is read-only; the copy must be writable
    before = old_rows(copy)
    fetch_before = [tuple(r) for r in rows(copy, "SELECT * FROM fetch_log ORDER BY id")]
    r = migrate_database(copy, tmp_path / "b")
    after = {x["id"]: dict(x) for x in rows(copy, "SELECT * FROM announcements")}
    assert len(before) == len(after) == 223 and set(before) == set(after)
    assert all(after[i]["dedup_key"] == before[i]["dedup_key"] and after[i]["raw_item"] == before[i]["raw_item"]
               and after[i]["first_seen_at"] == before[i]["fetched_at"] for i in before)
    assert [tuple(x)[:10] for x in rows(copy, "SELECT * FROM fetch_log ORDER BY id")] == [t[:10] for t in fetch_before]
    assert len(fetch_before) == 12 and r.backup_sha256
