"""Shared fixtures: a small main database with company announcements, and a throwaway labels database."""
from datetime import datetime, timezone

import pytest

from catalystiq.database import AnnouncementRepository, create_database
from tests.identity_helpers import collect, feed_doc

AT = datetime(2026, 12, 18, 9, 0, tzinfo=timezone.utc)
SUBJECTS = ["Updates", "General Updates", "Trading Window", "Bagging/Receiving of orders/contracts",
            "Press Release", "Credit Rating", "Copy of Newspaper Publication", "Acquisition",
            "Outcome of Board Meeting", "Security Cover Certificate"]


def _item(i: int, subject: str, company: str | None = None) -> str:
    company = company or f"Company {i:03d} Limited"
    return (f"<item><title>{company}</title><link>https://nsearchives.nseindia.com/corporate/C{i}.pdf</link>"
            f"<description>{company} has informed the Exchange about item {i} |SUBJECT: {subject}</description>"
            f"<pubDate>18-Dec-2026 {9 + i // 60:02d}:{i % 60:02d}:00</pubDate></item>")


@pytest.fixture(autouse=True)
def no_real_labels_database(tmp_path, monkeypatch):
    from catalystiq.importance import labels as L
    monkeypatch.setenv("CATALYSTIQ_LABELS_DB", str(tmp_path / "labels.db"))
    monkeypatch.setenv("CATALYSTIQ_LABELS_V2_DB", str(tmp_path / "labels_v2.db"))
    # Most tests exercise one undated, open sample: sample-v1 as it was before it was frozen. Tests of sample-v2
    # and of the freeze set these themselves.
    monkeypatch.setattr(L, "CURRENT_SAMPLE", "sample-v1")
    monkeypatch.setattr(L, "FROZEN_SAMPLES", frozenset())
    monkeypatch.setenv("CATALYSTIQ_AI_DB", str(tmp_path / "ai_predictions.db"))
    monkeypatch.setenv("CATALYSTIQ_OLLAMA_URL", "http://127.0.0.1:9")      # nothing listens: no real model is used


@pytest.fixture
def main_db(tmp_path):
    """60 company announcements over 10 subjects, plus 5 fund NAV notices that must never be sampled."""
    path = tmp_path / "main.db"
    conn = create_database(str(path))
    repo = AnnouncementRepository(conn)
    items = [_item(i, SUBJECTS[i % len(SUBJECTS)]) for i in range(60)]
    items += [_item(100 + i, "Declaration of NAV", f"Fund {i} Scheme") for i in range(5)]
    collect(repo, feed_doc(*items, built="18-Dec-2026 11:00:00"), AT, feed="Online_announcements")
    conn.close()
    return path


@pytest.fixture
def sampled(main_db, tmp_path):
    """The 60 filings drawn into a throwaway labels database (40 test, 20 practice)."""
    from catalystiq.importance import labels as L
    from catalystiq.importance import sample as S
    main = S.open_main_readonly(main_db)
    conn = L.connect(create=True)
    S.draw_sample(main, conn)
    conn.close()
    main.close()
    return tmp_path / "labels.db"
