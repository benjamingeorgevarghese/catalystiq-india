"""A small IPO database for the viewer-page tests and the CLI-output checks.

Built from the same feeds and page excerpts as test_ipo_details.py, with fixed times, so
the output is the same every run. Nothing here opens data/ipo.db.
"""
from __future__ import annotations

from datetime import datetime, timezone

from catalystiq.ipo import config
from catalystiq.ipo.docs.extract import extract
from catalystiq.ipo.docs.views import (format_details, format_upcoming)
from catalystiq.ipo.docs.report import format_documents
from catalystiq.ipo.report import format_events, format_issues, format_status
from catalystiq.ipo.watcher.run import IpoWatcher
from catalystiq.ipo.watcher.store import IpoRepository

from . import excerpts as X
from .conftest import FakeFetcher
from .test_ipo_details import (LALBABA_ISSUE, LALBABA_PAGES, LALBABA_PROSPECTUS, MEHTA_ADV, MEHTA_ISSUE,
                               MILESTONE_ADV, MILESTONE_ISSUE, MILESTONE_PAGES, VERITAS_ADV, VERITAS_ISSUE,
                               VERITAS_LISTING, _store)

__all__ = ["FakeFetcher", "X", "LALBABA_ISSUE", "LALBABA_PAGES", "LALBABA_PROSPECTUS", "MEHTA_ADV", "MEHTA_ISSUE",
           "MILESTONE_ADV", "MILESTONE_ISSUE", "MILESTONE_PAGES", "VERITAS_ADV", "VERITAS_ISSUE", "VERITAS_LISTING",
           "build_watcher_db", "build_full", "cli_outputs"]


def build_watcher_db(ipo_db, real_feeds, clock):
    IpoWatcher(FakeFetcher(real_feeds), IpoRepository(ipo_db), now=clock).run()
    return ipo_db


def build_full(db, clock):
    """Milestone and Lalbaba read; Veritas's two documents disagree on the closing date; Mehta is a scan."""
    _store(db, clock, MILESTONE_ADV, MILESTONE_PAGES)
    _store(db, clock, LALBABA_PROSPECTUS, LALBABA_PAGES)
    _store(db, clock, VERITAS_ADV, {2: "BID/OFFER CLOSED ON: FRIDAY, DECEMBER 11, 2026\n"})
    _store(db, clock, VERITAS_LISTING, {1: "BID/OFFER CLOSED ON: SATURDAY, DECEMBER 12, 2026\n"})
    _store(db, clock, MEHTA_ADV, {1: "", 2: "", 3: ""}, outcome="no_text")
    extract(db, clock())
    return db


def cli_outputs(db, clock) -> dict[str, str]:
    now = clock()
    out = {f"details_{i}": format_details(db, i, now) for i in (MEHTA_ISSUE, MILESTONE_ISSUE, VERITAS_ISSUE, LALBABA_ISSUE)}
    out["details_9999"] = repr(format_details(db, 9999, now))
    out["details_asked_at"] = format_details(db, MILESTONE_ISSUE, now, asked_at=True)
    out["upcoming_14"] = format_upcoming(db, now, 14)
    out["upcoming_1"] = format_upcoming(db, now, 1)
    out["documents_all"] = format_documents(db)
    out["documents_2"] = format_documents(db, MILESTONE_ISSUE)
    out["documents_none"] = format_documents(db, 9999)
    out["issues"] = format_issues(db)
    out["events"] = format_events(db, 14, now.astimezone(config.EXCHANGE_TZ).date())
    out["status"] = format_status(db, "X.db")
    return out
