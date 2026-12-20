"""Git must never contain databases, backups or secrets; the canonical DB must be safe from tests."""
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
HAS_GIT = (ROOT / ".git").exists()


def git(*args):
    return subprocess.run(["git", "-C", str(ROOT), *args], capture_output=True, text=True)


@pytest.mark.skipif(not HAS_GIT, reason="not a git checkout")
@pytest.mark.parametrize("path", [
    "data/catalystiq.db", "data/catalystiq.db-wal", "data/catalystiq.db-shm",
    "data/backups/anything.db", "data/backups/x.db.sha256", "data/backups/MANIFEST.sha256",
    "backup.sqlite3", ".env", ".env.production", "key.pem", "credentials.json", "secrets/token.txt"])
def test_sensitive_paths_are_ignored(path):
    assert git("check-ignore", "-q", path).returncode == 0, f"{path} is NOT ignored"


@pytest.mark.skipif(not HAS_GIT, reason="not a git checkout")
def test_gitkeep_and_env_example_are_not_ignored():
    assert git("check-ignore", "-q", "data/.gitkeep").returncode == 1
    assert git("check-ignore", "-q", ".env.example").returncode == 1


@pytest.mark.skipif(not HAS_GIT, reason="not a git checkout")
def test_no_database_or_secret_is_tracked():
    tracked = git("ls-files").stdout.split()
    bad = [t for t in tracked if t.endswith((".db", ".sqlite", ".sqlite3", ".db-wal", ".db-shm", ".pem", ".key"))
           or t.startswith(("data/backups", ".env")) or t == "data/catalystiq.db"]
    assert bad == []
