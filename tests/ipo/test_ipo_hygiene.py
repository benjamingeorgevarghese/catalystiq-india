"""Git must never pick up IPO data: the database, its backups, its locks or downloaded documents."""
from __future__ import annotations

import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
HAS_GIT = (ROOT / ".git").exists()


@pytest.mark.skipif(not HAS_GIT, reason="not a git checkout")
@pytest.mark.parametrize("path", [
    "data/ipo.db", "data/ipo.db-wal", "data/ipo.db-shm", "data/ipo.db.lock", "data/ipo.db.docs.lock",
    "data/backups/ipo/catalystiq_pre_v1_20261218T000000Z.db",
    "data/ipo_files/" + "a" * 64 + ".pdf", "data/ipo_files/" + "b" * 64 + ".zip"])
def test_ipo_data_is_ignored_by_git(path):
    result = subprocess.run(["git", "-C", str(ROOT), "check-ignore", "-q", path], capture_output=True)
    assert result.returncode == 0, f"{path} is NOT ignored"


def test_no_real_nse_document_is_kept_in_the_tests():
    """Tests make their own small PDFs; real NSE documents stay in data/ipo_files/ only."""
    big = [p for p in (ROOT / "tests").rglob("*") if p.suffix.lower() in (".pdf", ".zip")]
    assert big == []
