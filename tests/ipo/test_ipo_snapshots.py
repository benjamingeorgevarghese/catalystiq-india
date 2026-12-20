"""Owner-captured subscription snapshots: validation, atomicity, corrections and point-in-time reads."""
from __future__ import annotations

import sqlite3
from datetime import datetime, timedelta, timezone

import pytest

from catalystiq.ipo.snapshots import (SnapshotError, SnapshotRow, add_snapshot, effective_snapshots,
                                      latest_effective_snapshot, parse_as_of_ist, parse_row)
from catalystiq.ipo.watcher.run import IpoWatcher
from catalystiq.ipo.watcher.store import IpoRepository

from .conftest import FakeFetcher

T0 = datetime(2026, 12, 15, 12, 0, tzinfo=timezone.utc)       # 17:30 IST


@pytest.fixture
def issue(ipo_db, real_feeds, clock):
    IpoWatcher(FakeFetcher(real_feeds), IpoRepository(ipo_db), now=clock).run()
    return ipo_db.execute("SELECT i.id FROM ipo_issues i JOIN ipo_issuers s ON s.id=i.issuer_id "
                          "WHERE s.display_name='InCred Holdings Limited'").fetchone()[0]


def _add(conn, issue_id, *, at=T0, as_of="2026-12-15 17:00", rows=None, **kw):
    rows = rows or [parse_row("QIB times=75.48"), parse_row("TOTAL times=30.1")]
    return add_snapshot(conn, issue_id=issue_id, as_of_ist=as_of, rows=rows, source_ref="NSE IPO page",
                        captured_at=at, **kw)


@pytest.mark.parametrize("spec, expected", [
    ("QIB times=75.48", SnapshotRow("QIB", times_subscribed=75.48)),
    ("qib: times=75.48x", SnapshotRow("QIB", times_subscribed=75.48)),
    ("RETAIL offered=1,00,000 bid=2,50,000 apps=12,345",
     SnapshotRow("RETAIL", shares_offered=100000, shares_bid=250000, applications=12345)),
    ("TOTAL times=2.5 offered=1000 bid=2500 applications=7",
     SnapshotRow("TOTAL", 2.5, 1000, 2500, 7)),
])
def test_parse_row(spec, expected):
    assert parse_row(spec) == expected


@pytest.mark.parametrize("spec, message", [
    ("", "empty"),
    ("BOGUS times=1", "unknown category"),
    ("QIB", "give times="),
    ("QIB offered=1000", "give times="),
    ("QIB times", "cannot read"),
    ("QIB price=5", "cannot read"),
    ("QIB times=1 times=2", "given twice"),
    ("QIB times=abc", "not a number"),
    ("QIB times=-1", "zero or more"),
    ("QIB times=inf", "finite"),
    ("QIB times=nan", "finite"),
    ("QIB offered=-5 bid=1", "whole number"),
    ("QIB offered=0 bid=1", "more than zero"),
    ("QIB times=7 offered=10 bid=100", "does not match"),
])
def test_parse_row_refusals(spec, message):
    with pytest.raises(SnapshotError, match=message):
        parse_row(spec)


def test_times_tolerance_allows_rounding_on_the_page():
    parse_row("QIB times=75.48 offered=57736392 bid=4357745428")      # 75.4766... shown as 75.48


def test_as_of_is_ist():
    assert parse_as_of_ist("2026-12-15 17:00") == datetime(2026, 12, 15, 11, 30, tzinfo=timezone.utc)
    assert parse_as_of_ist("2026-12-15T17:00:30") == datetime(2026, 12, 15, 11, 30, 30, tzinfo=timezone.utc)
    with pytest.raises(SnapshotError, match="YYYY-MM-DD HH:MM"):
        parse_as_of_ist("15/12/2026 5pm")


def test_add_and_read_back(ipo_db, issue):
    sid = _add(ipo_db, issue, is_final=True, notes="close")
    snap = latest_effective_snapshot(ipo_db, issue, T0)
    assert snap["id"] == sid and snap["is_final"] == 1 and snap["notes"] == "close"
    assert snap["as_of"] == "2026-12-15T11:30:00.000000+00:00" and snap["as_of_raw"] == "2026-12-15 17:00"
    assert snap["captured_at"] == "2026-12-15T12:00:00.000000+00:00"
    assert snap["source_kind"] == "owner_capture" and snap["row_count"] == 2
    assert snap["rows"]["QIB"]["times_subscribed"] == 75.48 and set(snap["rows"]) == {"QIB", "TOTAL"}


@pytest.mark.parametrize("kwargs, message", [
    ({"as_of": "2026-12-15 18:00"}, "in the future"),                 # after the 17:30 IST capture
    ({"rows": [parse_row("QIB times=1"), parse_row("QIB times=2")]}, "appears twice"),
    ({"issue_id": 999}, "no issue #999"),
    ({"supersedes": 999}, "no snapshot #999"),
    ({"source_kind": "scraped"}, "unknown source kind"),
])
def test_refusals_store_nothing(ipo_db, issue, kwargs, message):
    issue_id = kwargs.pop("issue_id", issue)
    with pytest.raises(SnapshotError, match=message):
        _add(ipo_db, issue_id, **kwargs)
    assert ipo_db.execute("SELECT count(*) FROM ipo_subscription_snapshots").fetchone()[0] == 0


def test_empty_source_and_no_rows_are_refused(ipo_db, issue):
    with pytest.raises(SnapshotError, match="--source is required"):
        add_snapshot(ipo_db, issue_id=issue, as_of_ist="2026-12-15 17:00", rows=[parse_row("QIB times=1")],
                     source_ref="  ", captured_at=T0)
    with pytest.raises(SnapshotError, match="at least one"):
        add_snapshot(ipo_db, issue_id=issue, as_of_ist="2026-12-15 17:00", rows=[], source_ref="x", captured_at=T0)


def test_a_failing_row_leaves_no_half_snapshot(ipo_db, issue):
    bad = SnapshotRow("RETAIL", shares_offered=10, shares_bid=-1)     # passes Python checks, fails the database's
    with pytest.raises(sqlite3.IntegrityError):
        _add(ipo_db, issue, rows=[parse_row("QIB times=1"), bad])
    assert ipo_db.execute("SELECT count(*) FROM ipo_subscription_snapshots").fetchone()[0] == 0
    assert ipo_db.execute("SELECT count(*) FROM ipo_subscription_rows").fetchone()[0] == 0


def test_point_in_time_reads_ignore_later_captures(ipo_db, issue):
    first = _add(ipo_db, issue, as_of="2026-12-15 16:00")
    second = _add(ipo_db, issue, at=T0 + timedelta(hours=1), as_of="2026-12-15 17:00")
    assert [s["id"] for s in effective_snapshots(ipo_db, issue, T0)] == [first]
    assert [s["id"] for s in effective_snapshots(ipo_db, issue, T0 + timedelta(hours=1))] == [first, second]
    assert effective_snapshots(ipo_db, issue, T0 - timedelta(seconds=1)) == []


def test_snapshots_are_ordered_by_the_time_nse_stated(ipo_db, issue):
    late = _add(ipo_db, issue, as_of="2026-12-15 17:00")
    early = _add(ipo_db, issue, at=T0 + timedelta(minutes=1), as_of="2026-12-15 10:00")   # back-filled
    assert [s["id"] for s in effective_snapshots(ipo_db, issue, T0 + timedelta(hours=1))] == [early, late]


def test_corrections_replace_only_from_their_capture_time(ipo_db, issue):
    wrong = _add(ipo_db, issue, rows=[parse_row("QIB times=7.548")])
    fixed = _add(ipo_db, issue, at=T0 + timedelta(hours=2), rows=[parse_row("QIB times=75.48")], supersedes=wrong)
    before = effective_snapshots(ipo_db, issue, T0 + timedelta(hours=1))
    after = effective_snapshots(ipo_db, issue, T0 + timedelta(hours=2))
    assert [s["id"] for s in before] == [wrong]          # a decision made then saw the wrong figure
    assert [s["id"] for s in after] == [fixed]
    assert after[0]["supersedes_snapshot_id"] == wrong
    with pytest.raises(SnapshotError, match="already corrected"):
        _add(ipo_db, issue, at=T0 + timedelta(hours=3), supersedes=wrong)
    again = _add(ipo_db, issue, at=T0 + timedelta(hours=3), supersedes=fixed)        # correct the latest
    assert [s["id"] for s in effective_snapshots(ipo_db, issue, T0 + timedelta(hours=3))] == [again]


def test_a_correction_must_be_for_the_same_issue(ipo_db, issue):
    sid = _add(ipo_db, issue)
    other = ipo_db.execute("SELECT id FROM ipo_issues WHERE id<>? LIMIT 1", (issue,)).fetchone()[0]
    with pytest.raises(SnapshotError, match="belongs to issue"):
        _add(ipo_db, other, at=T0 + timedelta(hours=1), supersedes=sid)
