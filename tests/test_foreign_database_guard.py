"""The main database code refuses SQLite files that belong to another application.

The main CatalystIQ database never sets the SQLite header's application_id. A file that
has one set (for example the IPO module's data/ipo.db, marked 'IPO1') is refused before
anything is written: no backup copy, no journal-mode change, no migration attempt.
This test builds such a file itself; it deliberately does not import the IPO package.
"""
import hashlib
import sqlite3

import pytest

from catalystiq.database import SchemaVersionError, connect, create_database
from catalystiq.database.migrations import LATEST_VERSION
from catalystiq.database.migrator import MigrationError, migrate_database

FOREIGN_ID = int.from_bytes(b"IPO1", "big")


def _foreign(tmp_path, version):
    path = tmp_path / "foreign.db"
    conn = sqlite3.connect(path)
    conn.execute("CREATE TABLE other_app (x)")
    conn.execute(f"PRAGMA application_id={FOREIGN_ID}")
    conn.execute(f"PRAGMA user_version={version}")
    conn.commit()
    conn.close()
    return path


def _sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


@pytest.mark.parametrize("version", [0, 1, LATEST_VERSION])
def test_migrate_refuses_a_foreign_database(tmp_path, version):
    path = _foreign(tmp_path, version)
    before = _sha(path)
    for kwargs in ({}, {"dry_run": True}, {"create": True}):
        with pytest.raises(MigrationError, match="belongs to another application"):
            migrate_database(path, tmp_path / "backups", **kwargs)
    assert _sha(path) == before
    assert not (tmp_path / "backups").exists()                # no stray backup copy


@pytest.mark.parametrize("version", [1, LATEST_VERSION])     # even at a matching version number
def test_connect_refuses_a_foreign_database(tmp_path, version):
    path = _foreign(tmp_path, version)
    before = _sha(path)
    with pytest.raises(SchemaVersionError, match="belongs to another application"):
        connect(path)
    with pytest.raises(SchemaVersionError, match="belongs to another application"):
        connect(path, require_current=False)
    assert _sha(path) == before                                # journal mode untouched too
    assert not (tmp_path / "foreign.db-wal").exists()


def test_the_main_database_has_no_application_id(tmp_path):
    conn = create_database(tmp_path / "catalystiq.db")
    assert conn.execute("PRAGMA application_id").fetchone()[0] == 0
    conn.close()
    connect(tmp_path / "catalystiq.db").close()               # still opens normally
