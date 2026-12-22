"""IPOs about to open, from BSE's Notices feed. The layout and the notice titles are the ones BSE really uses."""
from __future__ import annotations

from datetime import date, datetime, timedelta, timezone

import pytest

from catalystiq.alerts import holdings as H
from catalystiq.alerts import ipos as I
from catalystiq.alerts import run as RUN
from catalystiq.alerts import store as ST
from catalystiq.collectors.nse_announcements.http_client import FeedFetchError
from catalystiq.viewer.queries import IST

from .conftest import NOW, FakeChannel, notice, notices_feed

EVENING = datetime(2026, 12, 21, 21, 30, tzinfo=IST)                      # a Monday
SAGAR = "Public issue of SAGAR DEFENCE ENGINEERING LIMITED - Allocation to Anchor Investor"


# ---------------------------------------------------------------- reading the feed
@pytest.mark.parametrize("title, company", [
    (SAGAR, "SAGAR DEFENCE ENGINEERING LIMITED"),
    ("Public issue of KRISHNA BUILDSPACE LIMITED- Allocation to Anchor Investor", "KRISHNA BUILDSPACE LIMITED"),
    ("Public Issue of NDR INVIT TRUST - Allocation to Anchor Investors", "NDR INVIT TRUST"),
    ("Public Issue of Adroit Industries (India) Limited. - Allocation to Anchor Investors",
     "Adroit Industries (India) Limited"),
    ("Public issue of Sahajanand Medical Technologies Limited -Allocation to Anchor Investor",
     "Sahajanand Medical Technologies Limited"),
    ("Public issue of A-One Steels Limited \u2013 Allocation to Anchor Investor", "A-One Steels Limited"),
])
def test_finds_the_company_in_every_wording_bse_uses(title, company):
    count, [opening] = I.read(notices_feed(notice(title, EVENING)))
    assert (count, opening.company, opening.anchors_on) == (1, company, date(2026, 12, 21))


@pytest.mark.parametrize("title", [
    "Listing of Equity Shares of Svatantra Microfin Limited", "SME IPO- Draft Offer Document ",
    "Update on ANJALI LABTECH LIMITED IPO", "Listing of Public Issue of Debentures of Adani Enterprises Limited",
    "Opening of Offer for Sale for INTELLIGENT SUPPLY CHAIN INFRASTRUCTURE TRUST \u2013 Live Activities Schedule"])
def test_other_notices_are_not_ipo_openings(title):
    assert I.read(notices_feed(notice(title, EVENING))) == (1, [])


@pytest.mark.parametrize("at, anchors_on, opens", [
    (datetime(2026, 12, 21, 21, 30, tzinfo=IST), date(2026, 12, 21), date(2026, 12, 22)),
    (datetime(2026, 12, 22, 0, 40, tzinfo=IST), date(2026, 12, 21), date(2026, 12, 22)),      # after midnight
    (datetime(2026, 12, 18, 20, 0, tzinfo=IST), date(2026, 12, 18), date(2026, 12, 21)),      # Friday -> Monday
])
def test_bidding_opens_on_the_next_working_day(at, anchors_on, opens):
    _, [opening] = I.read(notices_feed(notice(SAGAR, at)))
    assert (opening.anchors_on, opening.opens) == (anchors_on, opens)


def test_without_a_publication_time_the_notice_number_gives_the_day():
    feed = notices_feed(notice(SAGAR, EVENING)).replace(b"GMT", b"").replace(b"Mon, 21 Dec 2026", b"soon")
    assert I.read(feed)[1][0].anchors_on == date(2026, 12, 21)


def test_a_repeated_notice_counts_once_and_an_empty_day_is_fine():
    assert len(I.read(notices_feed(notice(SAGAR, EVENING, 45), notice(SAGAR, EVENING, 49)))[1]) == 1
    assert I.read(notices_feed()) == (0, [])


@pytest.mark.parametrize("answer", [
    b"<html><body>Access Denied</body></html>", b"Access Denied", b"",
    b'<!DOCTYPE rss [<!ENTITY a "b">]><rss><channel><item><title>&a;</title></item></channel></rss>'])
def test_anything_but_a_safe_feed_is_an_error(answer):
    with pytest.raises(I.FeedError):
        I.read(answer)


def test_the_alert_says_when_and_what_to_check():
    alert = I.opening_alert(I.read(notices_feed(notice(SAGAR, EVENING)))[1][0])
    assert alert.title == "IPO opens Tue 22 Dec: SAGAR DEFENCE ENGINEERING LIMITED"
    assert "given shares on 21 Dec" in alert.body and "market holiday" in alert.body
    assert alert.link == "https://www.bseindia.com/downloads/UploadDocs/Notices/20261221-49/20261221-49.pdf"


# ---------------------------------------------------------------- when to read it
def test_reads_about_once_an_hour_and_once_more_before_midnight():
    runs = [datetime(2026, 12, 21, 20, 7, tzinfo=IST) + timedelta(minutes=15 * n) for n in range(20)]
    state, read_at = I.FeedState(), []
    for now in runs:
        if I.due(state, now):
            state = I.worked(now)
            read_at.append(f"{now:%H:%M}")
    assert read_at == ["20:07", "21:07", "22:07", "23:07", "23:52", "00:52"]


def test_rests_longer_each_time_bse_refuses():
    state, now, waits = I.FeedState(), NOW, []
    for _ in range(8):
        state = I.failed(state, now, FeedFetchError("HTTP 403", 403))
        wait = next(m for m in range(0, 600, 5) if I.due(state, now + timedelta(minutes=m)))
        waits.append(wait)
        now += timedelta(minutes=wait)
    assert waits == [55, 55, 60, 120, 240, 360, 360, 360]
    assert I.failed(I.failed(I.FeedState(), NOW, FeedFetchError("no Wi-Fi")), NOW, I.FeedError("x")).refusals == 0
    assert I.worked(now) == I.FeedState(tried_at=now, ok_at=now)                     # one success ends it


# ---------------------------------------------------------------- in a run
class Feed:
    """Stands in for BSE; counts how often it is asked."""

    def __init__(self, *items, error=None):
        self.items, self.error, self.asked = items, error, 0

    def __call__(self):
        self.asked += 1
        if self.error:
            raise self.error
        return notices_feed(*self.items)


def test_an_opening_is_told_once_however_often_the_feed_repeats_it(paths):
    mac, feed = FakeChannel(), Feed(notice(SAGAR, EVENING))
    for minutes in range(0, 180, 15):
        RUN.run(*paths, [mac], EVENING + timedelta(minutes=minutes), feed)
    assert [t for t in mac.got if t.startswith("IPO")] == ["IPO opens Tue 22 Dec: SAGAR DEFENCE ENGINEERING LIMITED"]
    assert feed.asked == 4                                                            # 21:30, 22:30, 23:30, 23:45


def test_ipo_warnings_do_not_need_your_list(paths):
    paths[2].unlink()
    mac = FakeChannel()
    with pytest.raises(H.HoldingsError):
        RUN.run(*paths, [mac], EVENING, Feed(notice(SAGAR, EVENING)))
    assert mac.got == ["IPO opens Tue 22 Dec: SAGAR DEFENCE ENGINEERING LIMITED", "Alerts for your holdings are off"]


def test_a_feed_that_stays_unreadable_is_told_once_not_hidden(paths):
    mac, feed = FakeChannel(), Feed(error=FeedFetchError("HTTP 403", 403))
    for hours in range(0, 48):
        outcome = RUN.run(*paths, [mac], EVENING + timedelta(hours=hours), feed)
    assert mac.got.count("IPO warnings are off") == 1 and feed.asked < 15
    assert "HTTP 403" in RUN.run(*paths, [mac], EVENING + timedelta(days=4), feed).note
    store = ST.connect(paths[1])
    [row] = store.execute("SELECT body FROM alerts WHERE key LIKE 'ipo-feed:%'").fetchall()
    assert "could not be read yet: HTTP 403" in row["body"]
    store.close()
    assert outcome.problems == []                                                     # not a delivery problem


def test_a_short_outage_is_not_worth_an_alert(paths):
    mac, feed = FakeChannel(), Feed()
    RUN.run(*paths, [mac], EVENING, feed)
    feed.error = FeedFetchError("ConnectionError: no Wi-Fi")
    for hours in range(1, 20):
        RUN.run(*paths, [mac], EVENING + timedelta(hours=hours), feed)
    assert "IPO warnings are off" not in mac.got


def test_the_state_survives_between_runs(tmp_path):
    conn = ST.connect(tmp_path / "alerts.db")
    assert ST.ipo_feed(conn) == I.FeedState()
    now = datetime(2026, 12, 22, 6, 30, tzinfo=timezone.utc)
    for state in (I.worked(now), I.failed(I.worked(now), now, FeedFetchError("HTTP 403", 403))):
        ST.save_ipo_feed(conn, state)
        assert ST.ipo_feed(conn) == state
    conn.close()
