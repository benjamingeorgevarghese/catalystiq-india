"""Guards that pin today's CatalystIQ, so new work (first the IPO module) cannot change it by accident.

Each test fails loudly if existing behaviour moves:
  * the main database schema built by migrations m0001-m0003 (tables, indexes, triggers);
  * the released migration files themselves: a released migration is never edited;
  * the main migration chain: the next main migration is m0004 (Phase B2), which needs the
    owner's explicit approval, so adding any main migration must fail here first;
  * the announcement collector's default feeds and database path;
  * the collector's launchd job label;
  * import direction: no existing package imports the (future) catalystiq.ipo package;
  * git ignore rules for the future IPO database and its backups.

Changing a pinned value must be a deliberate, reviewed change, never a side effect.
These tests read code and build in-memory databases only; they never open data/.
"""
from __future__ import annotations

import ast
import hashlib
import subprocess
from pathlib import Path

import pytest

from catalystiq import config
from catalystiq.database import create_database
from catalystiq.database.migrations import LATEST_VERSION, MIGRATIONS
from catalystiq.scheduler import launchd

ROOT = Path(__file__).resolve().parent.parent
PACKAGE = ROOT / "catalystiq"
SCHEMA_FIXTURE = ROOT / "tests" / "fixtures" / "main_schema_v3.sql"

# SHA-256 of each released migration file. These equal the checksums recorded in the
# canonical database's schema_migrations table when the migrations were applied.
RELEASED_MIGRATIONS = {
    1: ("baseline", "m0001_baseline.py", "d405cc4f8eeebb9e36b0df06a6a143ea36498225bd2a4fa8e463e1fd4df61875"),
    2: ("core_v2", "m0002_core_v2.py", "0ff89892a156c6ba2f2204f651c90539a2b36665d4e0b09f6332519fd0d248d8"),
    3: ("identity", "m0003_identity.py", "22403ba2bca76c24452f8d18b8b3bda1284ef3b9c2345507e57d3127bf0f7e1a"),
}


def main_schema_dump(conn) -> str:
    """Every schema object's CREATE statement, in a stable order (the fixture's body)."""
    rows = conn.execute(
        "SELECT type, name, tbl_name, sql FROM sqlite_master "
        "WHERE name NOT LIKE 'sqlite_%' AND sql IS NOT NULL ORDER BY type, name").fetchall()
    return "\n".join(f"-- {t} {n} (on {tbl})\n{sql.strip()};\n" for t, n, tbl, sql in rows)


def _fixture_body() -> str:
    text = SCHEMA_FIXTURE.read_text()
    return text[text.index("\n\n") + 2:]          # drop the 3-line header comment


# ------------------------------------------------------------------ main database
def test_main_schema_matches_pinned_v3_schema():
    conn = create_database(":memory:")
    try:
        assert main_schema_dump(conn) == _fixture_body(), (
            "the main database schema changed; only an approved main-database migration "
            "(next: m0004, Phase B2) may change it, together with tests/fixtures/main_schema_v3.sql")
    finally:
        conn.close()


def test_main_database_has_no_ipo_objects():
    conn = create_database(":memory:")
    try:
        names = [r[0] for r in conn.execute("SELECT name FROM sqlite_master")]
    finally:
        conn.close()
    assert not [n for n in names if n.lower().startswith("ipo")], "IPO data belongs in its own database"


def test_main_migration_chain_is_pinned_at_m0003():
    assert LATEST_VERSION == 3
    assert [(m.version, m.name) for m in MIGRATIONS] == [(v, n) for v, (n, _, _) in RELEASED_MIGRATIONS.items()], (
        "a main-database migration was added or changed; m0004 is Phase B2 and needs explicit approval")


@pytest.mark.parametrize("version", sorted(RELEASED_MIGRATIONS))
def test_released_migration_files_are_unchanged(version):
    name, filename, expected = RELEASED_MIGRATIONS[version]
    path = PACKAGE / "database" / "migrations" / filename
    assert hashlib.sha256(path.read_bytes()).hexdigest() == expected, (
        f"released migration {filename} was edited; write a new migration instead")
    assert next(m for m in MIGRATIONS if m.version == version).source_file.resolve() == path.resolve()


# ------------------------------------------------------------------ collector and scheduler
def test_collector_default_feeds_are_pinned():
    assert config.DEFAULT_FEEDS == ["Online_announcements", "Board_Meetings", "Financial_Results", "Corporate_action"]


@pytest.mark.parametrize("ipo_feed", ["Offer_Documents", "Circulars"])
def test_ipo_feeds_are_not_collected_into_the_main_database(ipo_feed):
    assert ipo_feed not in config.DEFAULT_FEEDS


def test_main_database_path_is_pinned():
    assert config.DB_PATH == ROOT / "data" / "catalystiq.db"


def test_collector_launchd_label_is_pinned():
    assert launchd.LABEL == "local.catalystiq.collector"


# ------------------------------------------------------------------ import direction
def _imported_modules(path: Path, root: Path = ROOT) -> set[str]:
    """Absolute module names a source file imports (relative imports resolved against `root`)."""
    package_parts = list(path.relative_to(root).with_suffix("").parts[:-1])
    found: set[str] = set()
    for node in ast.walk(ast.parse(path.read_text(), filename=str(path))):
        if isinstance(node, ast.Import):
            found.update(alias.name for alias in node.names)
        elif isinstance(node, ast.ImportFrom):
            if node.level:
                base = package_parts[:len(package_parts) - (node.level - 1)]
                module = ".".join(base + ([node.module] if node.module else []))
            else:
                module = node.module or ""
            found.add(module)
            found.update(f"{module}.{alias.name}" for alias in node.names)
    return found


# The one exception (decision D1): this viewer page may import this one IPO module, and nothing else.
IPO_VIEW_EXCEPTION = ("catalystiq/viewer/views/ipos.py", "catalystiq.ipo.readonly")


def _ipo_imports(path: Path, root: Path = ROOT) -> list[str]:
    return sorted(m for m in _imported_modules(path, root) if m == "catalystiq.ipo" or m.startswith("catalystiq.ipo."))


def _ipo_import_offenders(package: Path, root: Path = ROOT) -> list[str]:
    """Files outside catalystiq/ipo that import IPO code, other than the single allowed file -> module pair."""
    allowed_file, allowed_module = IPO_VIEW_EXCEPTION
    offenders = []
    for path in sorted(package.rglob("*.py")):
        if (package / "ipo") in path.parents:
            continue
        bad = _ipo_imports(path, root)
        if path.relative_to(root).as_posix() == allowed_file:
            # `from catalystiq.ipo import readonly` is the same import as `import catalystiq.ipo.readonly`
            bad = [m for m in bad if m not in (allowed_module, "catalystiq.ipo")]
        if bad:
            offenders.append(f"{path.relative_to(root)}: {bad}")
    return offenders


def test_existing_packages_never_import_the_ipo_package_except_the_ipos_page():
    assert _ipo_import_offenders(PACKAGE) == []


def test_the_ipos_page_imports_exactly_the_readonly_module():
    page = ROOT / IPO_VIEW_EXCEPTION[0]
    assert _ipo_imports(page) == ["catalystiq.ipo", IPO_VIEW_EXCEPTION[1]] or _ipo_imports(page) == [IPO_VIEW_EXCEPTION[1]]


def test_the_ipo_exception_is_exact(tmp_path):
    """Any other viewer file, or any other IPO module from the page, is an offender."""
    views = tmp_path / "catalystiq" / "viewer" / "views"
    views.mkdir(parents=True)
    package = tmp_path / "catalystiq"
    page = views / "ipos.py"

    page.write_text("from catalystiq.ipo import readonly\nimport catalystiq.ipo.readonly as r\n")
    assert _ipo_import_offenders(package, tmp_path) == []

    for other in ("import catalystiq.ipo.db", "from catalystiq.ipo.docs.extract import current_facts",
                  "from catalystiq.ipo.report import ist", "from ...ipo.db import connect_ipo",
                  "from catalystiq.ipo import db", "import catalystiq.ipo.readonly.extra"):
        page.write_text("from catalystiq.ipo import readonly\n" + other + "\n")
        assert _ipo_import_offenders(package, tmp_path), other

    page.write_text("")
    for name in ("today.py", "ui.py"):                       # any other viewer file importing even readonly
        (views.parent / name if name == "ui.py" else views / name).write_text("from catalystiq.ipo import readonly\n")
        assert _ipo_import_offenders(package, tmp_path), name
        (views.parent / name if name == "ui.py" else views / name).write_text("import catalystiq.ipo.readonly\n")
        assert _ipo_import_offenders(package, tmp_path), name
        (views.parent / name if name == "ui.py" else views / name).unlink()

    collector = tmp_path / "catalystiq" / "collectors"
    collector.mkdir()
    (collector / "x.py").write_text("import catalystiq.ipo.readonly\n")
    assert _ipo_import_offenders(package, tmp_path)


def test_import_scanner_resolves_relative_and_absolute_imports(tmp_path):
    """The scanner itself must work, or the import-direction guard would pass vacuously."""
    found = _imported_modules(ROOT / "catalystiq" / "collectors" / "nse_announcements" / "__main__.py")
    assert "catalystiq.collectors.nse_announcements.runlock" in found       # "from .runlock import ..."
    assert "catalystiq.database" in found                                    # absolute import
    fake = tmp_path / "catalystiq" / "viewer" / "fake.py"                   # mirrors the real layout
    fake.parent.mkdir(parents=True)
    fake.write_text("from .. import ipo\nfrom ..ipo.watcher import x\nimport catalystiq.ipo.db\n")
    found = _imported_modules(fake, root=tmp_path)
    assert {"catalystiq.ipo", "catalystiq.ipo.watcher", "catalystiq.ipo.db"} <= found


# ------------------------------------------------------------------ git ignore rules
HAS_GIT = (ROOT / ".git").exists()


@pytest.mark.skipif(not HAS_GIT, reason="not a git checkout")
@pytest.mark.parametrize("path", [
    "data/ipo.db", "data/ipo.db-wal", "data/ipo.db-shm", "data/ipo.db.lock",
    "data/backups/ipo/ipo_pre_v1.db", "data/backups/ipo/ipo_pre_v1.db.sha256",
    "data/ipo_documents/INE000000000/prospectus.pdf"])
def test_future_ipo_data_paths_are_git_ignored(path):
    result = subprocess.run(["git", "-C", str(ROOT), "check-ignore", "-q", path], capture_output=True)
    assert result.returncode == 0, f"{path} is NOT ignored"
