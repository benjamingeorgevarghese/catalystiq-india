"""Shared fixtures for the IPO module's tests.

Every test uses an in-memory or tmp_path database. The real data/ipo.db is guarded the
same way as the main database: the IPO run lock is held for the whole session, and the
files must be byte-identical afterwards.
"""
from __future__ import annotations

import hashlib
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

from catalystiq.collectors.nse_announcements.http_client import FetchResult
from catalystiq.collectors.nse_announcements.runlock import run_lock
from catalystiq.ipo import config
from catalystiq.ipo.db import create_ipo_database
from catalystiq.ipo.watcher.store import IpoRepository

FIXTURES = Path(__file__).resolve().parent / "fixtures"
OFFER_2250 = FIXTURES / "offer_documents_2026-12-15_2250IST.xml"
OFFER_2330 = FIXTURES / "offer_documents_2026-12-15_2330IST.xml"
CIRCULARS_2330 = FIXTURES / "circulars_2026-12-15_2330IST.xml"
OFFER_URL = config.IPO_FEEDS["Offer_Documents"]
CIRCULARS_URL = config.IPO_FEEDS["Circulars"]

# 23:31 IST on 15-Dec-2026: one minute after NSE rebuilt both 23:30 fixtures.
FIXTURE_NOW = datetime(2026, 12, 15, 18, 1, tzinfo=timezone.utc)


def _sha(path: Path):
    return hashlib.sha256(path.read_bytes()).hexdigest() if path.exists() else None


def _folder_state(folder: Path):
    """Names, sizes and modification times of everything in the real document folder."""
    if not folder.exists():
        return None
    return sorted((str(p.relative_to(folder)), p.stat().st_size, p.stat().st_mtime_ns) for p in folder.rglob("*"))


@pytest.fixture(scope="session", autouse=True)
def real_ipo_database_is_never_touched_by_tests():
    """Fails the session if any test changed, created or removed data/ipo.db, its WAL sidecars or
    anything in data/ipo_files/. Both IPO locks are held, so no real watch or download can run."""
    db = config.IPO_DB_PATH
    watched = [db, db.with_name(db.name + "-wal"), db.with_name(db.name + "-shm")]
    folder = db.parent / config.FILES_DIRNAME
    with run_lock(db, wait_s=120), run_lock(f"{db}.docs", wait_s=120):
        before = [_sha(p) for p in watched], _folder_state(folder)
        yield
        after = [_sha(p) for p in watched], _folder_state(folder)
    assert after == before, "a test modified the real IPO database data/ipo.db or data/ipo_files/"


class FakeFetcher:
    """Serves fixed bytes (or raises fixed errors) per URL and records every request."""

    def __init__(self, responses: dict[str, bytes | Exception]):
        self.responses = dict(responses)
        self.calls: list[str] = []

    def get(self, url: str) -> FetchResult:
        self.calls.append(url)
        response = self.responses[url]
        if isinstance(response, Exception):
            raise response
        return FetchResult(response, 200, len(response), "identity")


class Clock:
    """A settable 'now' for the watcher and the CLI."""

    def __init__(self, start: datetime = FIXTURE_NOW):
        self.t = start

    def __call__(self) -> datetime:
        return self.t

    def advance(self, **kwargs) -> datetime:
        self.t += timedelta(**kwargs)
        return self.t


@pytest.fixture
def ipo_db():
    conn = create_ipo_database(":memory:")
    yield conn
    conn.close()


@pytest.fixture
def ipo_repo(ipo_db):
    return IpoRepository(ipo_db)


@pytest.fixture
def clock():
    return Clock()


@pytest.fixture
def real_feeds():
    """The 23:30 IST copies of both feeds."""
    return {OFFER_URL: OFFER_2330.read_bytes(), CIRCULARS_URL: CIRCULARS_2330.read_bytes()}
