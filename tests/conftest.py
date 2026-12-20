import hashlib
from pathlib import Path

import pytest
from catalystiq.collectors.nse_announcements.runlock import run_lock
from catalystiq.database import AnnouncementRepository, create_database

SAMPLE_RSS = """<rss version="2.0"><channel>
<lastBuildDate>Mon, 23 Nov 2026 10:49:42 +0530</lastBuildDate>
<item><title>Divgi Torqtransfer Systems Limited</title>
<link>https://nsearchives.nseindia.com/corporate/DIVGITTS.pdf</link>
<description>Divgi has informed the Exchange regarding results. |SUBJECT: Updates</description>
<pubDate>23-Nov-2026 10:47:02</pubDate></item>
<item><title>UTI Annual Interval Fund - I</title><link/>
<description>NAV is Rs. 37.3448. |SUBJECT: Declaration of NAV</description>
<pubDate>23-Nov-2026 10:47:00</pubDate></item>
<item><title>SG Mart Limited</title><link>https://x/y.xml</link>
<description>Board Meeting Intimation |Meeting Date: 26-Nov-2026</description>
<pubDate>not a date</pubDate></item>
<item><title/><description/><pubDate>23-Nov-2026 10:00:00</pubDate></item>
</channel></rss>"""


@pytest.fixture
def repo():
    return AnnouncementRepository(create_database(":memory:"))


CANONICAL = Path(__file__).resolve().parent.parent / "data" / "catalystiq.db"


def _sha(path: Path):
    return hashlib.sha256(path.read_bytes()).hexdigest() if path.exists() else None


@pytest.fixture(scope="session", autouse=True)
def canonical_database_is_never_touched_by_tests():
    """Fails the session if any test changed (or created/removed) data/catalystiq.db or its WAL sidecars.

    Holds the collector's run lock for the whole session (waiting for a run already in
    progress), so a scheduled collector run that fires meanwhile is skipped instead of
    changing the database under this check.
    """
    watched = [CANONICAL, CANONICAL.with_name(CANONICAL.name + "-wal"), CANONICAL.with_name(CANONICAL.name + "-shm")]
    with run_lock(CANONICAL, wait_s=120):
        before = [_sha(p) for p in watched]
        yield
        after = [_sha(p) for p in watched]
    assert after == before, "a test modified the canonical database data/catalystiq.db"


LABELS = Path(__file__).resolve().parent.parent / "data" / "labels.db"


@pytest.fixture(scope="session", autouse=True)
def labels_database_is_never_touched_by_tests():
    """Fails the session if any test created, changed or removed data/labels.db (the person's answer key)."""
    before = _sha(LABELS)
    yield
    assert _sha(LABELS) == before, "a test modified the labels database data/labels.db"


LABELS_V2 = Path(__file__).resolve().parent.parent / "data" / "labels_v2.db"


@pytest.fixture(scope="session", autouse=True)
def labels_v2_database_is_never_touched_by_tests():
    """Fails the session if any test created, changed or removed data/labels_v2.db (sample-v2's answer key)."""
    before = _sha(LABELS_V2)
    yield
    assert _sha(LABELS_V2) == before, "a test modified the labels database data/labels_v2.db"


AI_PREDICTIONS = Path(__file__).resolve().parent.parent / "data" / "ai_predictions.db"


@pytest.fixture(scope="session", autouse=True)
def ai_predictions_database_is_never_touched_by_tests():
    """Fails the session if any test created, changed or removed data/ai_predictions.db."""
    before = _sha(AI_PREDICTIONS)
    yield
    assert _sha(AI_PREDICTIONS) == before, "a test modified the AI predictions database data/ai_predictions.db"
