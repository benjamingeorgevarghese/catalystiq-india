"""The watcher end to end on the real feeds, plus its failure, gap and timeline rules."""
from __future__ import annotations

import json
import sqlite3
from datetime import date, datetime, timezone

import pytest

from catalystiq.collectors.nse_announcements.http_client import FeedFetchError, ResponseTooLarge
from catalystiq.ipo import config
from catalystiq.ipo.watcher.run import IpoWatcher, UnauthorisedSource
from catalystiq.ipo.watcher.store import IpoRepository, utc_iso

from .conftest import CIRCULARS_URL, FIXTURE_NOW, OFFER_2250, OFFER_2330, OFFER_URL, Clock, FakeFetcher

# Every event the two real 15-Dec feeds produce: (event date, type, company, ISIN, has an issue)
EXPECTED_EVENTS = {
    ("2026-09-30", "draft_filed", "Kasliwal Projects Limited", None, False),
    ("2026-11-03", "draft_filed", "Sahanaratnabh Limited", None, False),
    ("2026-11-06", "draft_filed", "Datasoft Computer Services Limited", None, False),
    ("2026-12-05", "draft_filed", "Doit Industries Limited", None, False),
    ("2026-12-11", "draft_filed", "Ask Food And Beverages Limited", None, False),
    ("2026-12-14", "advertisement_filed", "Mehta Hitech Industries Limited", "INE1FZX01016", True),
    ("2026-12-14", "advertisement_filed", "Milestone Gears Limited", "INE1V5E01021", True),
    ("2026-12-15", "advertisement_filed", "InCred Holdings Limited", "INE732W01014", True),
    ("2026-12-15", "advertisement_filed", "Veritas Finance Limited", "INE448U01011", True),
    ("2026-12-15", "prospectus_filed", "Lalbaba Engineering Limited", "INE1EEP01028", True),
    ("2026-12-15", "prospectus_filed", "Social Worth Technologies Limited", "INE563X01029", True),
    ("2026-12-15", "listing_circular", "Veritas Finance Limited", "INE448U01011", True),       # .zip
    ("2026-12-15", "listing_circular", "InCred Holdings Limited", "INE732W01014", True),       # .zip
    ("2026-12-15", "listing_circular", "Aditya Creative Ornaments Limited", None, True),
    ("2026-12-15", "trade_for_trade_circular", "Mehta Hitech Industries Limited", "INE1FZX01016", True),
}


def _watcher(conn, responses, clock):
    fetcher = FakeFetcher(responses)
    return IpoWatcher(fetcher, IpoRepository(conn), now=clock), fetcher


def _events(conn):
    return conn.execute("""SELECT e.event_date, e.event_type, s.display_name, s.isin, e.issue_id IS NOT NULL
                           FROM ipo_events e JOIN ipo_issuers s ON s.id = e.issuer_id""").fetchall()


def _count(conn, table, where="1"):
    return conn.execute(f"SELECT count(*) FROM {table} WHERE {where}").fetchone()[0]


def test_first_run_on_the_real_feeds(ipo_db, real_feeds, clock):
    watcher, fetcher = _watcher(ipo_db, real_feeds, clock)
    offer, circ = watcher.run()
    assert fetcher.calls == [OFFER_URL, CIRCULARS_URL]
    assert (offer.status, offer.items_seen, offer.items_new, offer.ipo_items_new, offer.events_new,
            offer.items_malformed) == ("ok", 17, 17, 11, 11, 1)
    assert (circ.status, circ.items_seen, circ.items_new, circ.ipo_items_new, circ.events_new,
            circ.items_malformed) == ("ok", 32, 32, 6, 6, 0)
    assert (offer.oldest_item_date, offer.newest_item_date) == (date(2026, 9, 30), date(2026, 12, 15))
    assert offer.overlap_with_previous is None and offer.gap_suspected is None    # no previous fetch

    rows = _events(ipo_db)
    assert len(rows) == 17                   # the 15 below, plus the second copy of two listing notices
    assert {tuple(r) for r in rows} == EXPECTED_EVENTS
    assert _count(ipo_db, "ipo_events", "event_type='listing_circular'") == 5
    assert _count(ipo_db, "ipo_issuers") == 12
    assert _count(ipo_db, "ipo_issues") == 7
    assert _count(ipo_db, "ipo_documents") == 17
    assert _count(ipo_db, "ipo_feed_items") == 49 and _count(ipo_db, "ipo_item_sightings") == 49
    assert _count(ipo_db, "ipo_item_classifications") == 49
    flags = ipo_db.execute("SELECT flag FROM ipo_quality_flags").fetchall()
    assert [f[0] for f in flags] == ["malformed_item"]

    # A company's later evidence joins its open issue: Veritas's advert and both listing notices.
    veritas = ipo_db.execute("SELECT DISTINCT e.issue_id FROM ipo_events e JOIN ipo_issuers s ON s.id=e.issuer_id "
                             "WHERE s.display_name='Veritas Finance Limited'").fetchall()
    assert len(veritas) == 1

    # The fetch log records the run, point in time.
    log = ipo_db.execute("SELECT * FROM ipo_fetch_log ORDER BY id").fetchall()
    assert [(r["feed"], r["status"], r["watcher_version"]) for r in log] == [
        ("Offer_Documents", "ok", config.WATCHER_VERSION), ("Circulars", "ok", config.WATCHER_VERSION)]
    assert log[0]["started_at"] == utc_iso(FIXTURE_NOW)
    assert log[0]["feed_built_at"] == "2026-12-15T18:00:07.000000+00:00"
    assert log[0]["feed_built_at_raw"] == "Tue, 15 Dec 2026 23:30:07 +0530"


def test_items_are_processed_oldest_first(ipo_db, real_feeds, clock):
    _watcher(ipo_db, real_feeds, clock)[0].run()
    first = ipo_db.execute("SELECT display_name FROM ipo_issuers ORDER BY id LIMIT 1").fetchone()[0]
    assert first == "Kasliwal Projects Limited"          # dated 30-Sep, though listed last in the feed


def test_second_run_adds_only_the_sightings(ipo_db, real_feeds, clock):
    watcher, _ = _watcher(ipo_db, real_feeds, clock)
    watcher.run()
    before = {t: _count(ipo_db, t) for t in ("ipo_feed_items", "ipo_item_classifications", "ipo_issuers",
                                              "ipo_issues", "ipo_events", "ipo_documents", "ipo_quality_flags")}
    clock.advance(minutes=5)
    offer, circ = watcher.run()
    # 16, not 17: NSE's blank item is seen every time but never counts towards the overlap
    assert (offer.items_new, offer.events_new, offer.overlap_with_previous, offer.gap_suspected) == (0, 0, 16, False)
    assert (circ.items_new, circ.events_new, circ.overlap_with_previous, circ.gap_suspected) == (0, 0, 32, False)
    assert offer.items_malformed == 1                    # still counted from the latest classification
    after = {t: _count(ipo_db, t) for t in before}
    assert after == before
    assert _count(ipo_db, "ipo_item_sightings") == 98


def test_a_rebuilt_feed_with_the_same_items_adds_nothing(ipo_db, real_feeds, clock):
    watcher, fetcher = _watcher(ipo_db, {**real_feeds, OFFER_URL: OFFER_2250.read_bytes()}, clock)
    watcher.run()
    fetcher.responses[OFFER_URL] = OFFER_2330.read_bytes()
    clock.advance(minutes=40)
    offer, _ = watcher.run()
    assert offer.items_new == 0 and offer.overlap_with_previous == 16     # the blank item is not counted


def test_stale_feed_is_marked_but_still_stored(ipo_db, real_feeds, clock):
    watcher, _ = _watcher(ipo_db, {**real_feeds, OFFER_URL: OFFER_2250.read_bytes()}, clock)
    offer, circ = watcher.run()                          # 22:50 build seen at 23:31 IST: 41 minutes old
    assert offer.status == "stale" and circ.status == "ok"
    assert offer.items_new == 17


def _rss(*items: str) -> bytes:
    return ("<rss><channel>" + "".join(items) + "</channel></rss>").encode()


def _offer(name: str, code: str, link: str, day: str) -> str:
    return (f"<item><title>{name}</title><link>{link}</link><description>{name} has filled {code} for its IPO "
            f"</description><pubDate>{day}</pubDate></item>")


def _circular(title: str, link: str, day: str) -> str:
    return f"<item><title>{title}</title><link>{link}</link><pubDate>{day} 00:00:00 +0530</pubDate></item>"


NSE = "https://nsearchives.nseindia.com/corporate/"
EMPTY_CIRCULARS = _rss()


def test_rolling_feed_gap_is_flagged(ipo_db, clock):
    watcher, fetcher = _watcher(ipo_db, {OFFER_URL: _rss(_offer("A Limited", "ADV", NSE + "a.pdf", "14-Dec-2026")),
                                         CIRCULARS_URL: EMPTY_CIRCULARS}, clock)
    watcher.run()
    fetcher.responses[OFFER_URL] = _rss(_offer("B Limited", "ADV", NSE + "b.pdf", "15-Dec-2026"))
    clock.advance(hours=6)
    offer, _ = watcher.run()
    assert offer.gap_suspected is True and offer.overlap_with_previous == 0
    flag = ipo_db.execute("SELECT * FROM ipo_quality_flags WHERE flag='feed_gap_suspected'").fetchone()
    assert flag["severity"] == "warning" and flag["item_id"] is None
    assert json.loads(flag["detail_json"])["window"] == "rolling"


def _circulars_run(ipo_db, first_at: datetime, second_at: datetime) -> bool:
    clock = Clock(first_at)
    watcher, fetcher = _watcher(ipo_db, {OFFER_URL: _rss(), CIRCULARS_URL: _rss(_circular(
        "Listing of Equity Shares of A Limited (IPO)", NSE + "CML1.pdf", "Tue, 15 Dec 2026"))}, clock)
    watcher.run()
    fetcher.responses[CIRCULARS_URL] = _rss(_circular("Listing of Equity Shares of B Limited (IPO)",
                                                      NSE + "CML2.pdf", "Wed, 16 Dec 2026"))
    clock.t = second_at
    return watcher.run()[1].gap_suspected


def test_daily_feed_rollover_at_midnight_is_not_a_gap(ipo_db):
    # 23:58 IST on the 15th, then 00:03 IST on the 16th: NSE started a new day's list
    assert _circulars_run(ipo_db, datetime(2026, 12, 15, 18, 28, tzinfo=timezone.utc),
                          datetime(2026, 12, 15, 18, 33, tzinfo=timezone.utc)) is False


def test_daily_feed_with_no_overlap_on_the_same_day_is_a_gap(ipo_db):
    # 10:00 IST and 16:00 IST on the 16th: the list should have overlapped
    assert _circulars_run(ipo_db, datetime(2026, 12, 16, 4, 30, tzinfo=timezone.utc),
                          datetime(2026, 12, 16, 10, 30, tzinfo=timezone.utc)) is True


@pytest.mark.parametrize("error, kind, http_status", [
    (FeedFetchError("connection reset"), "network", None),
    (FeedFetchError("HTTP 503", http_status=503), "http", 503),
    (ResponseTooLarge("body over limit"), "size_limit", None),
    (b"<rss><channel>", "parse", 200),                       # fetched fine, unusable body
    (b"<!DOCTYPE rss><rss><channel/></rss>", "forbidden_xml", 200),
])
def test_a_failing_feed_is_recorded_and_the_other_still_runs(ipo_db, real_feeds, clock, error, kind, http_status):
    watcher, _ = _watcher(ipo_db, {**real_feeds, OFFER_URL: error}, clock)
    offer, circ = watcher.run()
    assert (offer.status, offer.error_kind, offer.http_status) == ("error", kind, http_status)
    assert circ.status == "ok" and circ.items_new == 32
    row = ipo_db.execute("SELECT * FROM ipo_fetch_log WHERE feed='Offer_Documents'").fetchone()
    assert (row["status"], row["error_kind"]) == ("error", kind) and row["finished_at"] is not None
    assert _count(ipo_db, "ipo_feed_items", "feed='Offer_Documents'") == 0


def test_storage_error_rolls_back_the_feed_and_is_raised(ipo_db, real_feeds, clock, monkeypatch):
    watcher, fetcher = _watcher(ipo_db, real_feeds, clock)
    calls = {"n": 0}
    original = IpoRepository.add_classification

    def failing(self, *args, **kwargs):
        calls["n"] += 1
        if calls["n"] == 3:
            raise sqlite3.IntegrityError("simulated storage failure")
        return original(self, *args, **kwargs)

    monkeypatch.setattr(IpoRepository, "add_classification", failing)
    with pytest.raises(sqlite3.IntegrityError, match="simulated"):
        watcher.run()
    assert fetcher.calls == [OFFER_URL]                  # the run stops loudly
    row = ipo_db.execute("SELECT * FROM ipo_fetch_log").fetchone()
    assert (row["status"], row["error_kind"]) == ("error", "storage")
    assert "simulated storage failure" in row["error"]
    for table in ("ipo_feed_items", "ipo_item_sightings", "ipo_item_classifications", "ipo_events", "ipo_issuers"):
        assert _count(ipo_db, table) == 0, table

    monkeypatch.setattr(IpoRepository, "add_classification", original)
    clock.advance(minutes=5)
    offer, circ = watcher.run()                          # the next run recovers everything
    assert (offer.items_new, circ.items_new) == (17, 32)


def test_abandoned_fetches_are_closed_before_a_run(ipo_db, real_feeds, clock):
    repo = IpoRepository(ipo_db)
    stuck = repo.begin_fetch("Offer_Documents", OFFER_URL, clock())
    repo.commit()
    clock.advance(minutes=5)
    _watcher(ipo_db, real_feeds, clock)[0].run()
    row = ipo_db.execute("SELECT * FROM ipo_fetch_log WHERE id=?", (stuck,)).fetchone()
    assert (row["status"], row["error_kind"]) == ("error", "abandoned")


@pytest.mark.parametrize("feeds", [
    {"Offer_Documents": "https://www.nseindia.com/api/ipo-current-issue"},
    {"Offer_Documents": CIRCULARS_URL},
    {"Online_announcements": "https://nsearchives.nseindia.com/content/RSS/Online_announcements.xml"},
])
def test_unapproved_sources_are_refused_before_any_fetch(ipo_db, clock, feeds):
    watcher, fetcher = _watcher(ipo_db, {}, clock)
    with pytest.raises(UnauthorisedSource):
        watcher.run(feeds)
    assert fetcher.calls == [] and _count(ipo_db, "ipo_fetch_log") == 0


# ---------------------------------------------------------------- timeline rules


def _run_items(ipo_db, clock, offer_items=(), circular_items=()):
    watcher, _ = _watcher(ipo_db, {OFFER_URL: _rss(*offer_items), CIRCULARS_URL: _rss(*circular_items)}, clock)
    clock.advance(minutes=5)
    return watcher.run()


def _issue_of(ipo_db, link):
    return ipo_db.execute("SELECT issue_id FROM ipo_events WHERE link=?", (NSE + link,)).fetchone()[0]


def test_drafts_are_pipeline_and_later_documents_open_an_issue(ipo_db, clock):
    _run_items(ipo_db, clock, [_offer("Alpha Limited", "DP_DRHP", NSE + "drhp.zip", "01-Jun-2026"),
                               _offer("Alpha Limited", "PROSP", NSE + "FP_INE1EEP01028.pdf", "10-Dec-2026")])
    assert _issue_of(ipo_db, "drhp.zip") is None
    assert _issue_of(ipo_db, "FP_INE1EEP01028.pdf") is not None
    issuer = ipo_db.execute("SELECT * FROM ipo_issuers").fetchone()
    assert issuer["isin"] == "INE1EEP01028"              # set once, from the prospectus file name


def test_listing_grace_and_issue_age_rules(ipo_db, clock):
    _run_items(ipo_db, clock, [_offer("Alpha Limited", "PROSP", NSE + "p1.pdf", "01-Jan-2026")],
               [_circular("Listing of Equity Shares of Alpha Limited (IPO)", NSE + "CML1.pdf", "Mon, 05 Jan 2026")])
    _run_items(ipo_db, clock, [_offer("Alpha Limited", "ADV", NSE + "adv_20d.pdf", "25-Jan-2026"),   # 20 days on
                               _offer("Alpha Limited", "ADV", NSE + "adv_40d.pdf", "14-Feb-2026")])  # 40 days on
    first = _issue_of(ipo_db, "p1.pdf")
    assert _issue_of(ipo_db, "adv_20d.pdf") == first
    assert _issue_of(ipo_db, "CML1.pdf") == first
    assert _issue_of(ipo_db, "adv_40d.pdf") != first     # a new attempt


def test_evidence_more_than_a_year_later_opens_a_new_issue(ipo_db, clock):
    _run_items(ipo_db, clock, [_offer("Beta Limited", "ADV", NSE + "old.pdf", "01-Jan-2025"),
                               _offer("Beta Limited", "ADV", NSE + "new.pdf", "15-Dec-2026")])
    assert _issue_of(ipo_db, "old.pdf") != _issue_of(ipo_db, "new.pdf")


def test_isin_match_wins_over_a_different_name(ipo_db, clock):
    _run_items(ipo_db, clock, [_offer("Gamma Limited", "PROSP", NSE + "FP_INE1EEP01028_A.pdf", "10-Dec-2026")])
    _run_items(ipo_db, clock, [_offer("Gamma Ltd (formerly Gamma Pvt Ltd)", "ADV",
                                      NSE + "ADV_INE1EEP01028_B.pdf", "11-Dec-2026")])
    assert _count(ipo_db, "ipo_issuers") == 1
    flag = ipo_db.execute("SELECT * FROM ipo_quality_flags WHERE flag='name_differs_for_isin'").fetchone()
    assert flag is not None and flag["issuer_id"] == 1


def test_conflicting_isin_for_the_same_name_is_not_linked(ipo_db, clock):
    _run_items(ipo_db, clock, [_offer("Delta Limited", "PROSP", NSE + "FP_INE1EEP01028.pdf", "10-Dec-2026")])
    _run_items(ipo_db, clock, [_offer("Delta Limited", "ADV", NSE + "ADV_INE448U01011.pdf", "11-Dec-2026")])
    assert _count(ipo_db, "ipo_events") == 1             # the conflicting item waits for a human
    assert _count(ipo_db, "ipo_quality_flags", "flag='isin_conflict'") == 1
    assert ipo_db.execute("SELECT isin FROM ipo_issuers").fetchone()[0] == "INE1EEP01028"


def test_near_duplicate_names_are_flagged_never_merged(ipo_db, clock):
    _run_items(ipo_db, clock, [_offer("Social Worth Technologies Limited", "ADV", NSE + "a.pdf", "10-Dec-2026"),
                               _offer("SocialWorth Technologies Ltd", "ADV", NSE + "b.pdf", "11-Dec-2026")])
    assert _count(ipo_db, "ipo_issuers") == 2
    assert _count(ipo_db, "ipo_quality_flags", "flag='possible_duplicate_issuer'") == 1


def test_a_corrected_item_is_new_evidence_but_not_a_second_event(ipo_db, clock):
    _run_items(ipo_db, clock, [_offer("Epsilon Limited", "ADV", NSE + "e.pdf", "10-Dec-2026")])
    _run_items(ipo_db, clock, [_offer("Epsilon Limited ", "ADV", NSE + "e.pdf", "10-Dec-2026")
                               .replace("</title>", "</title><guid>e</guid>")])
    assert _count(ipo_db, "ipo_feed_items", "feed='Offer_Documents'") == 2
    assert _count(ipo_db, "ipo_events") == 1


def test_off_archive_links_make_an_event_without_a_document(ipo_db, clock):
    _run_items(ipo_db, clock, [_offer("Zeta Limited", "ADV", "https://example.com/zeta.pdf", "10-Dec-2026")])
    event = ipo_db.execute("SELECT * FROM ipo_events").fetchone()
    assert event["link"] is None
    assert _count(ipo_db, "ipo_documents") == 0
    assert _count(ipo_db, "ipo_quality_flags", "flag='unexpected_link_host'") == 1


def test_unknown_codes_stay_in_the_pipeline(ipo_db, clock):
    _run_items(ipo_db, clock, [_offer("Eta Limited", "NEWCODE", NSE + "n.pdf", "10-Dec-2026")])
    event = ipo_db.execute("SELECT * FROM ipo_events").fetchone()
    assert (event["event_type"], event["issue_id"]) == ("other_document_filed", None)
    assert _count(ipo_db, "ipo_quality_flags", "flag='unknown_document_code'") == 1
