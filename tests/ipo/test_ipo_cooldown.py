"""Phase I1b: pausing a feed NSE refuses, and the gap check ignoring NSE's blank item."""
from __future__ import annotations

from datetime import datetime, timedelta, timezone

import pytest

from catalystiq.collectors.nse_announcements.http_client import FeedFetchError
from catalystiq.ipo.watcher.cooldown import cooldown, pause_length, refusal_streak
from catalystiq.ipo.watcher.run import IpoWatcher
from catalystiq.ipo.watcher.store import IpoRepository, from_utc_iso

from .conftest import CIRCULARS_URL, OFFER_URL, FakeFetcher

T0 = datetime(2026, 12, 16, 6, 0, tzinfo=timezone.utc)


def _row(status, minutes, error_kind=None, http_status=None):
    return {"status": status, "error_kind": error_kind, "http_status": http_status,
            "started_at": (T0 + timedelta(minutes=minutes)).isoformat(timespec="microseconds")}


def refused(minutes, code=403):
    return _row("error", minutes, "http", code)


def network(minutes):
    return _row("error", minutes, "network")


def http_error(minutes, code):
    return _row("error", minutes, "http", code)


def good(minutes, status="ok"):
    return _row(status, minutes, http_status=200)


def newest_first(*rows):
    return sorted(rows, key=lambda r: r["started_at"], reverse=True)


def at(minutes):
    return T0 + timedelta(minutes=minutes)


# --- the rule itself ----------------------------------------------------------

def test_two_refusals_do_not_pause():
    assert cooldown(newest_first(refused(0), refused(15)), at(16)) is None


def test_three_refusals_pause_for_an_hour_from_the_latest():
    rows = newest_first(refused(0), refused(15, 429), refused(30))
    pause = cooldown(rows, at(31))
    assert pause is not None and pause.refusals == 3
    assert pause.last_refusal_at == at(30) and pause.until == at(90)
    assert cooldown(rows, at(89)) is not None
    assert cooldown(rows, at(90)) is None            # the pause has ended; the next run tries again


@pytest.mark.parametrize("refusals, hours", [(3, 1), (4, 2), (5, 4), (6, 6), (7, 6), (20, 6)])
def test_pauses_double_up_to_six_hours(refusals, hours):
    assert pause_length(refusals) == timedelta(hours=hours)
    rows = newest_first(*(refused(15 * i) for i in range(refusals)))
    latest = 15 * (refusals - 1)
    assert cooldown(rows, at(latest + 1)).until == at(latest) + timedelta(hours=hours)


def test_a_successful_fetch_resets_the_count():
    for status in ("ok", "stale"):
        rows = newest_first(refused(0), refused(15), refused(30), good(45, status), refused(60))
        assert refusal_streak(rows)[0] == 1
        assert cooldown(rows, at(61)) is None


def test_network_and_other_http_errors_neither_count_nor_reset():
    rows = newest_first(refused(0), network(15), refused(30), http_error(45, 500),
                        http_error(60, 404), refused(75), network(90))
    assert refusal_streak(rows) == (3, at(75))
    assert cooldown(rows, at(91)).until == at(135)


def test_network_errors_alone_never_pause():
    rows = newest_first(*(network(15 * i) for i in range(10)))
    assert refusal_streak(rows) == (0, None) and cooldown(rows, at(200)) is None


# --- in the watcher -----------------------------------------------------------

def _offer_rows(repo):
    return [r for r in repo.conn.execute("SELECT * FROM ipo_fetch_log WHERE feed='Offer_Documents' ORDER BY id")]


def test_the_watcher_pauses_a_refused_feed_and_sends_no_request(ipo_db, clock, real_feeds):
    fetcher = FakeFetcher({**real_feeds, OFFER_URL: FeedFetchError("HTTP 403 Forbidden", http_status=403)})
    repo = IpoRepository(ipo_db)
    watcher = IpoWatcher(fetcher, repo, now=clock)
    for _ in range(3):
        offer, circulars = watcher.run()
        assert offer.status == "error" and offer.error_kind == "http"
        clock.advance(minutes=15)
    third_refusal = from_utc_iso(_offer_rows(repo)[-1]["started_at"])

    offer, circulars = watcher.run()                          # 4th run: paused
    assert offer.status == "paused" and offer.paused_until == third_refusal + timedelta(hours=1)
    assert "refused it 3 times in a row" in offer.error and "no request sent" in offer.error
    assert fetcher.calls.count(OFFER_URL) == 3                # nothing was sent while paused
    assert len(_offer_rows(repo)) == 3                        # and nothing was stored
    assert fetcher.calls.count(CIRCULARS_URL) == 4            # the other feed carried on
    assert circulars.status in ("ok", "stale")

    clock.t = third_refusal + timedelta(hours=1)              # pause over: try once more
    offer, _ = watcher.run()
    assert offer.status == "error" and fetcher.calls.count(OFFER_URL) == 4
    fourth_refusal = from_utc_iso(_offer_rows(repo)[-1]["started_at"])
    clock.advance(minutes=15)
    offer, _ = watcher.run()
    assert offer.status == "paused" and offer.paused_until == fourth_refusal + timedelta(hours=2)

    fetcher.responses[OFFER_URL] = real_feeds[OFFER_URL]      # NSE allows it again
    clock.t = fourth_refusal + timedelta(hours=2)
    offer, _ = watcher.run()
    assert offer.status in ("ok", "stale")
    clock.advance(minutes=15)
    offer, _ = watcher.run()
    assert offer.status in ("ok", "stale")                    # the count was reset
    assert fetcher.calls.count(OFFER_URL) == 6


def test_network_errors_never_pause_the_watcher(ipo_db, clock, real_feeds):
    fetcher = FakeFetcher({**real_feeds, OFFER_URL: FeedFetchError("connection failed: no route to host")})
    watcher = IpoWatcher(fetcher, IpoRepository(ipo_db), now=clock)
    for _ in range(6):
        offer, _ = watcher.run()
        assert offer.status == "error" and offer.error_kind == "network"
        clock.advance(minutes=15)
    assert fetcher.calls.count(OFFER_URL) == 6


# --- the gap check ignores NSE's blank item -------------------------------------

BLANK = "<item><title/><link/><description> has filled  for its IPO </description><pubDate/></item>"


def _offer_feed(*companies: str) -> bytes:
    items = "".join(
        f"<item><title>{name} Limited</title>"
        f"<link>https://nsearchives.nseindia.com/corporate/DP_DRHP_{name.upper()}_15122026.pdf</link>"
        f"<description>{name} Limited has filled DP_DRHP for its IPO </description>"
        f"<pubDate>15-Dec-2026</pubDate></item>" for name in companies)
    return (f'<rss version="2.0"><channel><title>NSE Offer documents</title>'
            f"<lastBuildDate>Tue, 15 Dec 2026 23:30:07 +0530</lastBuildDate>{BLANK}{items}</channel></rss>").encode()


def test_the_blank_item_does_not_hide_a_gap(ipo_db, clock, real_feeds):
    fetcher = FakeFetcher({**real_feeds, OFFER_URL: _offer_feed("Alpha", "Beta")})
    watcher = IpoWatcher(fetcher, IpoRepository(ipo_db), now=clock)
    first, _ = watcher.run()
    assert first.items_malformed == 1

    fetcher.responses[OFFER_URL] = _offer_feed("Gamma", "Delta")   # only the blank item is shared
    clock.advance(minutes=1)
    second, _ = watcher.run()
    assert second.overlap_with_previous == 0 and second.gap_suspected is True

    fetcher.responses[OFFER_URL] = _offer_feed("Delta", "Epsilon")  # one real item shared: no gap
    clock.advance(minutes=1)
    third, _ = watcher.run()
    assert third.overlap_with_previous == 1 and third.gap_suspected is False
