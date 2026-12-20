"""The IPO module stays isolated from the existing CatalystIQ system, in both directions.

Complements tests/test_isolation_guards.py, which pins the main side (schema, migration
chain, collector feeds, paths) without importing the IPO package.
"""
from __future__ import annotations

import hashlib
import re
import sqlite3
import sys
from pathlib import Path

import pytest

from catalystiq import config as main_config
from catalystiq.database import SchemaVersionError, connect, create_database
from catalystiq.database.migrator import MigrationError, database_fingerprint, migrate_database
from catalystiq.ipo import config
from catalystiq.ipo.__main__ import main
from catalystiq.ipo.db import IpoSchemaError, connect_ipo, migrate_ipo_database
from tests.test_isolation_guards import _imported_modules

from .conftest import FakeFetcher
from .pdfs import make_pdf

ROOT = Path(__file__).resolve().parents[2]
IPO_PACKAGE = ROOT / "catalystiq" / "ipo"
IPO_SOURCES = sorted(IPO_PACKAGE.rglob("*.py"))

# The only pieces of existing code the IPO module may use, and exactly which names.
ALLOWED_EXISTING = {
    "catalystiq.collectors.nse_announcements.http_client": {"FeedFetcher", "FeedFetchError", "ResponseTooLarge"},
    "catalystiq.collectors.nse_announcements.runlock": {"run_lock", "CollectorBusy"},
    "catalystiq.collectors.nse_announcements.parser": {"parse_timestamp"},
    "catalystiq.database.migrator": {"MigrationError", "MigrationReport", "_run_in_transaction", "_user_tables",
                                     "database_fingerprint", "make_verified_backup"},
    "catalystiq.database.migrations": {"Migration"},
}
THIRD_PARTY = {"defusedxml", "pypdf"}       # pypdf reads document pages (phase I2); requests stays out


def _allowed(module: str) -> bool:
    top = module.split(".")[0]
    if top in sys.stdlib_module_names or top in THIRD_PARTY:
        return True
    if module == "catalystiq.ipo" or module.startswith("catalystiq.ipo."):
        return True
    if module in ALLOWED_EXISTING:
        return True
    parent, _, name = module.rpartition(".")
    return name in ALLOWED_EXISTING.get(parent, set())


def test_ipo_sources_found():
    assert len(IPO_SOURCES) >= 12


@pytest.mark.parametrize("path", IPO_SOURCES, ids=lambda p: str(p.relative_to(IPO_PACKAGE)))
def test_ipo_imports_only_allowlisted_code(path):
    bad = sorted(m for m in _imported_modules(path, root=ROOT) if not _allowed(m))
    assert bad == [], f"{path.relative_to(ROOT)} imports {bad}"


def test_allowlist_check_catches_forbidden_imports():
    for forbidden in ["catalystiq.config", "catalystiq.database", "catalystiq.database.connect",
                      "catalystiq.database.migrations.MIGRATIONS", "catalystiq.database.migrator.migrate_database",
                      "catalystiq.collectors.nse_announcements.collector", "catalystiq.scheduler", "requests",
                      "catalystiq.viewer"]:
        assert not _allowed(forbidden), forbidden


@pytest.mark.parametrize("path", IPO_SOURCES, ids=lambda p: str(p.relative_to(IPO_PACKAGE)))
def test_ipo_code_never_names_the_main_database_or_website_apis(path):
    text = path.read_text()
    assert "catalystiq.db" not in text
    assert re.search(r"(?<!IPO_)DB_PATH", text) is None
    for forbidden in ("www.nseindia.com", "nseindia.com/api", "/api/"):
        assert forbidden not in text, f"{path.name} mentions {forbidden}"


def test_fetch_allowlist_is_exactly_the_two_official_rss_feeds():
    assert config.IPO_FEEDS == {
        "Offer_Documents": "https://nsearchives.nseindia.com/content/RSS/Offer_Documents.xml",
        "Circulars": "https://nsearchives.nseindia.com/content/RSS/Circulars.xml",
    }
    assert config.ALLOWED_FETCH_URLS == frozenset(config.IPO_FEEDS.values())
    assert set(config.FEED_WINDOWS) == set(config.IPO_FEEDS)


def test_ipo_and_main_feeds_are_disjoint():
    assert set(config.IPO_FEEDS).isdisjoint(main_config.DEFAULT_FEEDS)


def test_ipo_paths_are_separate_from_the_main_database():
    assert config.IPO_DB_PATH == ROOT / "data" / "ipo.db" != main_config.DB_PATH
    assert config.IPO_BACKUP_DIR == ROOT / "data" / "backups" / "ipo"
    assert config.IPO_DB_PATH.name != main_config.DB_PATH.name        # so the run locks differ too


def test_no_test_outside_tests_ipo_imports_the_ipo_package():
    offenders = []
    for path in sorted((ROOT / "tests").rglob("*.py")):
        if (ROOT / "tests" / "ipo") in path.parents:
            continue
        bad = [m for m in _imported_modules(path, root=ROOT) if m == "catalystiq.ipo" or m.startswith("catalystiq.ipo.")]
        if bad:
            offenders.append(f"{path.relative_to(ROOT)}: {bad}")
    assert offenders == []


def _sha(path: Path):
    return hashlib.sha256(path.read_bytes()).hexdigest() if path.exists() else None


def test_a_full_ipo_session_leaves_a_main_database_byte_identical(tmp_path, monkeypatch, real_feeds, capsys):
    """Point the main config at a throw-away main database, run every IPO command, compare bytes."""
    main_db = tmp_path / "catalystiq.db"
    create_database(main_db).close()
    monkeypatch.setattr(main_config, "DB_PATH", main_db)
    watched = [main_db, Path(f"{main_db}-wal"), Path(f"{main_db}-shm"), Path(f"{main_db}.lock")]
    before = [_sha(p) for p in watched]
    ipo_db, fetcher = tmp_path / "ipo" / "ipo.db", FakeFetcher(real_feeds)
    ipo_db.parent.mkdir()
    common = ["--db", str(ipo_db), "--backup-dir", str(tmp_path / "ipo" / "backups")]
    documents = FakeFetcher({"https://nsearchives.nseindia.com/corporate/ADV_INE1FZX01016_14DEC2026.pdf":
                             make_pdf(["PRICE BAND: Rs 100 to Rs 110 per equity share"])})
    for argv in (["migrate", "--create"], ["watch"], ["watch"], ["status"], ["events"], ["issues"], ["flags"],
                 ["snapshot", "add", "--issue", "3", "--as-of", "2026-12-15 17:00", "--source", "NSE IPO page",
                  "--row", "TOTAL times=30.1"], ["snapshot", "list", "--issue", "3"],
                 ["docs", "fetch", "--document", "6"], ["docs", "list"], ["docs", "extract"],
                 ["details", "--issue", "1"], ["upcoming"]):
        assert main(common + argv, fetcher_factory=lambda: fetcher, document_fetcher_factory=lambda: documents,
                    sleep=lambda s: None) == 0, argv
    assert len(documents.calls) == 1 and (ipo_db.parent / "ipo_files").is_dir()
    assert [_sha(p) for p in watched] == before
    assert sorted(p.name for p in tmp_path.iterdir()) == ["catalystiq.db", "ipo"]


def test_ipo_code_refuses_the_main_database(tmp_path):
    main_db = tmp_path / "catalystiq.db"
    create_database(main_db).close()
    before = _sha(main_db)
    with pytest.raises(IpoSchemaError):
        connect_ipo(main_db)
    with pytest.raises(MigrationError, match="not a CatalystIQ IPO database"):
        migrate_ipo_database(main_db, tmp_path / "b", create=True)
    assert _sha(main_db) == before and not (tmp_path / "b").exists()


def test_main_code_refuses_an_ipo_database(tmp_path):
    """The main side checks the application_id too, so neither side can open or migrate the other's file."""
    ipo_db = tmp_path / "ipo.db"
    migrate_ipo_database(ipo_db, tmp_path / "b", create=True)
    before = _sha(ipo_db)
    with pytest.raises(SchemaVersionError, match="belongs to another application"):
        connect(ipo_db)
    with pytest.raises(MigrationError, match="belongs to another application"):
        migrate_database(ipo_db, tmp_path / "main_backups")
    assert _sha(ipo_db) == before
    assert not (tmp_path / "main_backups").exists()
