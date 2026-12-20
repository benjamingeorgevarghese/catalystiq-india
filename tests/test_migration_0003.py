"""Migration 0003 on a v2 database that holds the real historical duplicates (rows 182-187, 466-472)."""
import json
import shutil
import sqlite3
from pathlib import Path

import pytest

from catalystiq.database import connect
from catalystiq.database.migrations import LATEST_VERSION, m0003_identity
from catalystiq.database.migrator import MigrationError, database_fingerprint, migrate_database
from tests.golden_vectors_v2 import GOLDEN_V2
from tests.helpers import rows
from tests.identity_helpers import REAL_IDS, build_time, collect, make_legacy_db, open_repo

OWNERS = {182, 183, 184, 185, 186, 187, 469}
COPIES = {471: 182, 472: 183, 470: 184, 468: 185, 466: 186, 467: 187}       # copy -> owner (verified in Phase A)
ROOT = Path(__file__).resolve().parent.parent
CANONICAL = ROOT / "data" / "catalystiq.db"


@pytest.fixture
def legacy(tmp_path):
    return make_legacy_db(tmp_path / "legacy.db"), tmp_path / "backups"


def snapshot(path):
    return {t: [tuple(r) for r in rows(path, f"SELECT * FROM {t} ORDER BY rowid")]
            for t in ("announcements", "fetch_log", "announcement_sources", "announcement_quality_flags",
                      "announcement_processing")}


def test_legacy_fixture_mirrors_the_real_database(legacy):
    path, _ = legacy
    ids = [r[0] for r in rows(path, "SELECT id FROM announcements ORDER BY id")]
    assert ids == REAL_IDS["build1"] + REAL_IDS["build2"] and len(ids) == 13
    assert rows(path, "PRAGMA user_version")[0][0] == 2


def test_migration_preserves_every_historical_row_and_fingerprint(legacy):                    # test 19
    path, bdir = legacy
    before = snapshot(path)
    report = migrate_database(path, bdir)
    assert (report.from_version, report.to_version) == (2, LATEST_VERSION) and report.backup_sha256
    after = snapshot(path)
    for t in ("announcements", "announcement_sources", "announcement_processing"):
        assert after[t] == before[t], t
    assert [r[:-1] for r in after["fetch_log"]] == before["fetch_log"]            # + items_new_variants (NULL)
    assert all(r[-1] is None for r in after["fetch_log"])
    assert after["announcement_quality_flags"][:len(before["announcement_quality_flags"])] == \
        before["announcement_quality_flags"]
    labels = [label for label, _ in report.checks]
    assert "announcements: every row identical in every column" in labels
    assert all(res.startswith("ok") for _, res in report.checks)


def test_backfill_registers_seven_owners_and_flags_six_copies(legacy):
    path, bdir = legacy
    migrate_database(path, bdir)
    v1 = rows(path, "SELECT k.key, k.announcement_id, a.dedup_key FROM announcement_identity_keys k "
                    "JOIN announcements a ON a.id=k.announcement_id WHERE k.namespace='nse_item_v1'")
    assert len(v1) == 13 and all(key == own for key, _, own in v1)
    v2 = {r["announcement_id"]: r["key"] for r in rows(
        path, "SELECT * FROM announcement_identity_keys WHERE namespace='corporate_action_content_v2'")}
    assert set(v2) == OWNERS
    names = {r["id"]: r["company_name_clean"] for r in rows(path, "SELECT id, company_name_clean FROM announcements")}
    assert all(GOLDEN_V2[names[i]] == k for i, k in v2.items())
    dup = {r["announcement_id"]: json.loads(r["detail_json"]) for r in rows(
        path, "SELECT * FROM announcement_quality_flags WHERE flag='historical_content_duplicate'")}
    assert {i: d["owner_announcement_id"] for i, d in dup.items()} == COPIES
    assert all(d["differs_only_in"] == "pubDate" for d in dup.values())
    assert rows(path, "SELECT count(*) FROM announcement_variants")[0][0] == 13
    pol = rows(path, "SELECT * FROM feed_policies")
    assert [(p["feed_name"], p["dedup_algorithm"], p["identity_namespace"], p["pubdate_semantics"],
             p["semantics_basis"]) for p in pol] == [
        ("Corporate_action", 2, "corporate_action_content_v2", "feed_generation", "observed")]
    assert "not confirmed by NSE" in pol[0]["evidence"]


def test_after_migration_a_rebuild_routes_to_the_owners_without_new_rows(legacy):             # test 15
    path, bdir = legacy
    migrate_database(path, bdir)
    repo = open_repo(path)
    r = collect(repo, "build3", build_time("build3"))
    assert (r.items_new, r.items_new_variants) == (0, 7)
    new_forms = rows(path, "SELECT announcement_id, published_at_raw FROM announcement_variants "
                           "WHERE published_at_raw='23-Nov-2026 06:11:49'")
    assert {x[0] for x in new_forms} == OWNERS                                       # never to a copy
    assert rows(path, "SELECT count(*) FROM announcements")[0][0] == 13
    # every owner now shows its full observation history
    assert [x[0] for x in rows(path, "SELECT published_at_raw FROM announcement_variants WHERE announcement_id=183 "
                                     "ORDER BY id")] == ["23-Nov-2026 10:11:55", "23-Nov-2026 06:11:49"]
    # re-serving older builds maps each exact form to the row that already holds it
    for b in ("build1", "build2"):
        again = collect(repo, b, build_time("build3"))
        assert (again.items_new, again.items_new_variants) == (0, 0)
    repo.conn.close()


def test_backup_of_a_wal_database_is_one_self_contained_file(legacy):
    path, bdir = legacy
    c = sqlite3.connect(str(path)); c.execute("PRAGMA journal_mode=WAL"); c.close()
    report = migrate_database(path, bdir)
    assert sorted(p.name for p in bdir.iterdir()) == [report.backup_path.name, report.backup_path.name + ".sha256"]
    c = sqlite3.connect(report.backup_path.resolve().as_uri() + "?mode=ro", uri=True)
    assert c.execute("PRAGMA journal_mode").fetchone()[0] == "delete"
    c.close()


def test_rerun_is_a_noop_and_dry_run_changes_nothing(legacy):
    path, bdir = legacy
    fp = database_fingerprint(path)
    dry = migrate_database(path, bdir, dry_run=True)
    assert dry.dry_run and database_fingerprint(path) == fp and not list(bdir.glob("*.db"))
    migrate_database(path, bdir)
    assert migrate_database(path, bdir).noop


def test_connect_refuses_v2_until_migrated(legacy):
    path, bdir = legacy
    from catalystiq.database import SchemaVersionError
    with pytest.raises(SchemaVersionError, match="schema v2"):
        connect(path)


# ---------------------------------------------------------------- rollback
def _assert_untouched(path, fp):
    assert database_fingerprint(path) == fp
    c = sqlite3.connect(str(path))
    assert c.execute("PRAGMA user_version").fetchone()[0] == 2
    names = {r[0] for r in c.execute("SELECT name FROM sqlite_master")}
    assert not names & {"feed_policies", "announcement_identity_keys", "announcement_variants"}
    assert "items_new_variants" not in [r[1] for r in c.execute("PRAGMA table_info(fetch_log)")]
    c.close()


@pytest.mark.parametrize("step", ["create_identity_keys", "create_variants", "flag_historical_rows",
                                  "extend_fetch_log_and_finish"])
def test_injected_failure_at_each_step_rolls_back(legacy, monkeypatch, step):
    path, bdir = legacy
    fp = database_fingerprint(path)

    def boom(*a, **k):
        raise RuntimeError(f"injected failure in {step}")
    monkeypatch.setattr(m0003_identity, step, boom)
    with pytest.raises(MigrationError, match=r"rolled back; database content unchanged \(verified\)"):
        migrate_database(path, bdir)
    _assert_untouched(path, fp)


@pytest.mark.parametrize("step, sql, caught_by", [
    ("create_identity_keys", "DELETE FROM announcement_identity_keys WHERE announcement_id=469 "
                             "AND namespace='corporate_action_content_v2'", "algorithm-2 key is not registered"),
    ("create_identity_keys", "UPDATE announcement_identity_keys SET announcement_id=471 WHERE announcement_id=182 "
                             "AND namespace='corporate_action_content_v2'", "owned by its earliest row"),
    ("create_variants", "UPDATE announcement_variants SET published_at_raw='23-Nov-2026 12:11:55' WHERE "
                        "announcement_id=182", "variants reproduce"),
    ("create_variants", "UPDATE announcement_variants SET pubdate_semantics='announcement_publication'",
     "classified feed_generation"),
    ("flag_historical_rows", "DELETE FROM announcement_quality_flags WHERE flag='historical_content_duplicate' "
                             "AND announcement_id=466", "historical_content_duplicate flags"),
    ("flag_historical_rows", "UPDATE fetch_log SET items_new=99 WHERE id=1", "fetch_log: every original column"),
    ("flag_historical_rows", "UPDATE announcement_sources SET last_seen_fetch_id=1 WHERE announcement_id=466",
     "announcement_sources identical"),
    ("flag_historical_rows", "INSERT INTO feed_policies (feed_name, dedup_algorithm, identity_namespace, "
                             "pubdate_semantics, semantics_basis, evidence, decided_by, effective_from) VALUES "
                             "('Board_Meetings', 1, 'nse_item_v1', 'unknown', 'assumed', 'x', 'x', 'x')",
     "no other feed policy"),
])
def test_tampering_during_migration_is_caught_and_rolled_back(legacy, monkeypatch, step, sql, caught_by):
    path, bdir = legacy
    fp = database_fingerprint(path)
    original = getattr(m0003_identity, step)

    def tampering(*a, **k):
        out = original(*a, **k)
        a[0].execute(sql)
        return out
    monkeypatch.setattr(m0003_identity, step, tampering)
    with pytest.raises(MigrationError, match=f"unchanged \\(verified\\).*{caught_by}"):
        migrate_database(path, bdir)
    _assert_untouched(path, fp)


# ---------------------------------------------------------------- the real database (copy only)
def _real_v2_source() -> Path | None:
    """The newest pre-v2 backup, else the canonical DB if it is still at v2 with an empty WAL."""
    backups = sorted((ROOT / "data" / "backups").glob("catalystiq_pre_v2_*.db"))
    if backups:
        return backups[-1]
    wal = CANONICAL.with_name(CANONICAL.name + "-wal")
    if CANONICAL.exists() and (not wal.exists() or wal.stat().st_size == 0):
        c = sqlite3.connect(CANONICAL.resolve().as_uri() + "?mode=ro&immutable=1", uri=True)
        try:
            if c.execute("PRAGMA user_version").fetchone()[0] == 2:
                return CANONICAL
        finally:
            c.close()
    return None


REAL = _real_v2_source()


@pytest.mark.skipif(REAL is None, reason="no local v2 copy of the real database (not in git)")
def test_real_database_copy_migrates_and_absorbs_the_live_rebuild(tmp_path):
    copy = tmp_path / "real.db"
    shutil.copyfile(REAL, copy)                                         # plain read of the source; never opened
    before = snapshot(copy)
    migrate_database(copy, tmp_path / "b")
    after = snapshot(copy)
    assert after["announcements"] == before["announcements"] and len(after["announcements"]) == 285
    v2 = {r[0] for r in rows(copy, "SELECT announcement_id FROM announcement_identity_keys "
                                   "WHERE namespace='corporate_action_content_v2'")}
    assert v2 == OWNERS
    dup = {r[0]: json.loads(r[1])["owner_announcement_id"] for r in rows(
        copy, "SELECT announcement_id, detail_json FROM announcement_quality_flags "
              "WHERE flag='historical_content_duplicate'")}
    assert dup == COPIES
    repo = open_repo(copy)
    r = collect(repo, "build3", build_time("build3"))
    assert (r.items_new, r.items_new_variants) == (0, 7)
    assert repo.count() == 285
    repo.conn.close()
