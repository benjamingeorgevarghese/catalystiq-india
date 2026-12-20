"""Phase I1b: feed freshness monitoring (`health`) and the failure report (`failures`)."""
from __future__ import annotations

from datetime import datetime, timedelta

import pytest

from catalystiq.collectors.nse_announcements.http_client import FeedFetchError
from catalystiq.ipo import config, health
from catalystiq.ipo.__main__ import main
from catalystiq.ipo.watcher.run import IpoWatcher
from catalystiq.ipo.watcher.store import IpoRepository

from .conftest import CIRCULARS_URL, FIXTURE_NOW, OFFER_URL, Clock, FakeFetcher

IST = config.EXCHANGE_TZ


@pytest.fixture
def watch(ipo_db, clock, real_feeds):
    fetcher = FakeFetcher(real_feeds)
    watcher = IpoWatcher(fetcher, IpoRepository(ipo_db), now=clock)

    def run(offer=None):
        if offer is not None:
            fetcher.responses[OFFER_URL] = offer
        return watcher.run()

    run.fetcher, run.watcher = fetcher, watcher
    return run


def verdicts(conn, now):
    feeds, _, level = health.evaluate(conn, now)
    return {f.feed: f.verdict for f in feeds}, level


def test_never_fetched_is_not_running(ipo_db, clock):
    assert verdicts(ipo_db, clock()) == ({"Offer_Documents": "not running", "Circulars": "not running"}, 1)


def test_a_fresh_good_fetch_is_healthy(ipo_db, clock, watch):
    watch()                                       # 23:31 IST; NSE rebuilt both feeds at 23:30
    assert verdicts(ipo_db, clock.advance(minutes=5)) == ({"Offer_Documents": "healthy", "Circulars": "healthy"}, 0)


def test_a_stale_feed_is_delayed(ipo_db, clock, watch):
    clock.advance(minutes=40)                     # NSE's copy is now 41 minutes old
    watch()
    assert verdicts(ipo_db, clock()) == ({"Offer_Documents": "delayed", "Circulars": "delayed"}, 1)


def test_one_failure_is_retrying_and_three_are_failing(ipo_db, clock, watch):
    watch()
    clock.advance(minutes=15)
    watch(offer=FeedFetchError("connection failed"))
    assert verdicts(ipo_db, clock())[0]["Offer_Documents"] == "retrying"
    for _ in range(2):
        clock.advance(minutes=15)
        watch()
    feeds, _, level = health.evaluate(ipo_db, clock())
    offer = feeds[0]
    assert (offer.verdict, offer.failures_in_a_row, level) == ("failing", 3, 2)
    assert offer.last_good is not None and offer.last_24h == {"ok": 1, "stale": 0, "error": 3}


def test_refusals_show_as_paused_and_count_as_failing(ipo_db, clock, watch):
    for _ in range(3):
        watch(offer=FeedFetchError("HTTP 403 Forbidden", http_status=403))
        clock.advance(minutes=15)
    feeds, _, level = health.evaluate(ipo_db, clock())
    assert feeds[0].verdict == "paused" and feeds[0].pause.refusals == 3 and level == 2
    text, exit_level = health.health_report(ipo_db, clock())
    assert "no requests until" in text and exit_level == 2


def test_no_fetch_for_45_minutes_is_not_running(ipo_db, clock, watch):
    watch()
    assert verdicts(ipo_db, clock.advance(minutes=45))[0]["Offer_Documents"] == "healthy"
    assert verdicts(ipo_db, clock.advance(minutes=1)) == (
        {"Offer_Documents": "not running", "Circulars": "not running"}, 1)


# --- the pre-midnight Circulars capture ----------------------------------------

def _circulars_at(watcher, clock, when_ist: datetime):
    clock.t = when_ist
    watcher.watch_feed("Circulars", CIRCULARS_URL)


def test_pre_midnight_capture_per_day(ipo_db, clock, watch):
    w = watch.watcher
    _circulars_at(w, clock, datetime(2026, 12, 13, 14, 0, tzinfo=IST))      # first fetch ever, afternoon
    _circulars_at(w, clock, datetime(2026, 12, 13, 23, 55, tzinfo=IST))     # captured
    _circulars_at(w, clock, datetime(2026, 12, 14, 23, 10, tzinfo=IST))     # too early: missed
    _circulars_at(w, clock, datetime(2026, 12, 15, 23, 30, tzinfo=IST))     # window start: captured
    now = datetime(2026, 12, 16, 10, 0, tzinfo=IST)
    days = health.pre_midnight_captures(ipo_db, now)
    assert [(d.isoformat(), ok) for d, ok in days] == [
        ("2026-12-13", True), ("2026-12-14", False), ("2026-12-15", True)]    # nothing before the first fetch
    assert health.evaluate(ipo_db, now)[2] == 1           # both feeds 'not running' anyway

    _circulars_at(w, clock, datetime(2026, 12, 17, 0, 5, tzinfo=IST))       # just after midnight: too late
    _circulars_at(w, clock, datetime(2026, 12, 17, 10, 0, tzinfo=IST))
    now = datetime(2026, 12, 17, 10, 5, tzinfo=IST)
    assert health.pre_midnight_captures(ipo_db, now)[-1] == (now.date() - timedelta(days=1), False)
    text, _ = health.health_report(ipo_db, now)
    assert "16-Dec MISSED" in text and "15-Dec captured" in text


@pytest.mark.parametrize("on_the_14th, level", [(None, 1), ((23, 45), 0)])
def test_missing_yesterdays_capture_is_a_warning(ipo_db, clock, watch, on_the_14th, level):
    _circulars_at(watch.watcher, clock, datetime(2026, 12, 13, 15, 0, tzinfo=IST))
    if on_the_14th:
        _circulars_at(watch.watcher, clock, datetime(2026, 12, 14, *on_the_14th, tzinfo=IST))
    clock.t = FIXTURE_NOW                                   # 23:31 IST on the 15th: both feeds fresh
    watch()
    assert verdicts(ipo_db, FIXTURE_NOW + timedelta(minutes=4)) == (
        {"Offer_Documents": "healthy", "Circulars": "healthy"}, level)


# --- reports and the command line ------------------------------------------------

def test_failures_report(ipo_db, clock, watch):
    watch()
    clock.advance(minutes=15)
    watch(offer=FeedFetchError("connection failed"))
    clock.advance(minutes=15)
    for _ in range(3):
        watch(offer=FeedFetchError("HTTP 429 Too Many Requests", http_status=429))
        clock.advance(minutes=15)
    text = health.failures_report(ipo_db, clock(), days=7)
    assert "failed fetches: 4 (http 3, network 1)" in text
    assert "latest failure:" in text and "HTTP 429" in text
    assert "paused: no requests until" in text
    circulars_part = text.split("Circulars", 1)[1]
    assert "stale fetches:" in circulars_part             # the fixture ages as the clock moves on


def test_failures_report_with_nothing_wrong(ipo_db, clock, watch):
    watch()
    text = health.failures_report(ipo_db, clock.advance(minutes=1), days=7)
    assert text.count("    none") == 2


@pytest.fixture
def cli(tmp_path, real_feeds):
    clock = Clock()
    fetcher = FakeFetcher(real_feeds)
    db = tmp_path / "ipo.db"

    def run(*argv):
        return main(["--db", str(db), "--backup-dir", str(tmp_path / "backups"), *argv],
                    fetcher_factory=lambda: fetcher, now=clock)

    assert run("migrate", "--create") == 0
    return run, clock, fetcher, db


def test_health_command_exit_codes(cli, capsys):
    run, clock, fetcher, db = cli
    capsys.readouterr()
    assert run("health") == 1                              # never fetched
    assert run("watch") == 0
    clock.advance(minutes=5)
    capsys.readouterr()
    assert run("health") == 0
    out = capsys.readouterr().out
    assert "Offer_Documents  healthy" in out and "Overall: healthy (exit 0)" in out
    fetcher.responses[OFFER_URL] = FeedFetchError("connection failed")
    for _ in range(3):
        clock.advance(minutes=15)
        run("watch")
    assert run("health") == 2


def test_health_and_failures_never_write(cli, capsys):
    run, clock, fetcher, db = cli
    run("watch")
    before = db.read_bytes()
    clock.advance(minutes=5)
    assert run("health") == 0 and run("failures", "--days", "3") == 0
    assert db.read_bytes() == before
    assert "in the last 3 days" in capsys.readouterr().out


def test_health_on_a_missing_database(tmp_path, capsys):
    assert main(["--db", str(tmp_path / "none.db"), "health"]) == 3
    assert "not ready" in capsys.readouterr().err
