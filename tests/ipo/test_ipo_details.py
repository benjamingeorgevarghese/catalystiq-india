"""Step B in the database: rules runs, stored details, the point-in-time views and `upcoming`."""
from __future__ import annotations

import sqlite3

import pytest

from catalystiq.ipo.docs import extract as ex
from catalystiq.ipo.docs.extract import current_facts, details_by_field, extract
from catalystiq.ipo.docs.pdftext import Page, Reading
from catalystiq.ipo.docs.store import DocsRepository
from catalystiq.ipo.docs.views import format_details, format_runs, format_upcoming
from catalystiq.ipo.watcher.run import IpoWatcher
from catalystiq.ipo.watcher.store import IpoRepository

from . import excerpts as X
from .conftest import FakeFetcher

# Documents the test feeds register (the same numbers as in the real database):
MEHTA_ADV, MILESTONE_ADV, VERITAS_ADV, LALBABA_PROSPECTUS, VERITAS_LISTING = 6, 7, 10, 11, 12
MILESTONE_ISSUE, VERITAS_ISSUE, LALBABA_ISSUE, MEHTA_ISSUE = 2, 5, 6, 1


@pytest.fixture
def db(ipo_db, real_feeds, clock):
    IpoWatcher(FakeFetcher(real_feeds), IpoRepository(ipo_db), now=clock).run()
    return ipo_db


def _store(db, clock, document_id, pages: dict[int, str], *, outcome="text", sha=None) -> int:
    """A finished download of `document_id` as one PDF whose pages are `pages` (others empty)."""
    repo = DocsRepository(db)
    url = db.execute("SELECT url FROM ipo_documents WHERE id=?", (document_id,)).fetchone()[0]
    download_id = repo.begin_download(document_id, url, clock())
    file_id = repo.add_file(sha or f"{document_id:064x}", 1000, "pdf", clock())
    repo.finish_download(download_id, clock(), file_id=file_id, http_status=200, size=1000)
    count = max(pages) if pages else 1
    page_list = tuple(Page(i, None, pages.get(i, "")) for i in range(1, count + 1))
    reading = Reading(outcome, page_list if outcome == "text" else tuple(Page(i, None, "") for i in range(1, count + 1)))
    reading_id = repo.add_reading(file_id, reading, clock())
    db.commit()
    return reading_id


MILESTONE_PAGES = {1: X.MILESTONE_P1_0 + "\n" + X.MILESTONE_P1_1 + "\n" + X.MILESTONE_P1_2 + "\n" + X.MILESTONE_P1_3,
                   2: X.MILESTONE_P2_2}
LALBABA_PAGES = {2: X.LALBABA_P2_0, 3: X.LALBABA_P3_0, 9: X.LALBABA_P9_0, 12: X.LALBABA_P12_0}


def test_a_run_stores_every_detail_with_its_page_and_verbatim_quote(db, clock):
    reading = _store(db, clock, MILESTONE_ADV, MILESTONE_PAGES)
    runs = extract(db, clock())
    assert [(r.document_id, r.reading_id, r.pages_read, r.unverified) for r in runs] == [(MILESTONE_ADV, reading, 2, 0)]
    facts = db.execute("SELECT * FROM ipo_facts ORDER BY id").fetchall()
    assert len(facts) == runs[0].details_found == 14
    run = db.execute("SELECT * FROM ipo_extraction_runs").fetchone()
    assert (run["extractor"], run["extractor_version"], run["details_found"]) == ("rules", 1, 14)
    for f in facts:
        page = MILESTONE_PAGES[f["page_index"]]
        assert f["quote"] in page and f["value_raw"] in f["quote"]
        assert (f["check_status"], f["extractor"], f["extractor_version"]) == ("verified", "rules", 1)
        assert (f["issuer_id"], f["issue_id"], f["document_id"]) == (7, MILESTONE_ISSUE, MILESTONE_ADV)
        assert f["rule"] and f["extracted_at"] == run["ran_at"]
    by_field = {f["field"]: (f["value"], f["page_index"]) for f in facts}
    assert by_field["bid_close_date"] == ("2026-12-10", 2) and by_field["offer_amount"] == ("9750000000", 1)


def test_the_same_rules_never_read_the_same_pages_twice(db, clock):
    _store(db, clock, MILESTONE_ADV, MILESTONE_PAGES)
    assert len(extract(db, clock())) == 1
    assert extract(db, clock.advance(minutes=5)) == []
    assert db.execute("SELECT count(*) FROM ipo_extraction_runs").fetchone()[0] == 1


def test_only_text_readings_of_stored_documents_are_read(db, clock):
    reading = _store(db, clock, MEHTA_ADV, {1: "", 2: "", 3: ""}, outcome="no_text")
    assert extract(db, clock()) == []
    with pytest.raises(sqlite3.IntegrityError, match="text pages of a file from its own document"):
        db.execute("""INSERT INTO ipo_extraction_runs (document_id, reading_id, extractor, extractor_version, ran_at,
                        pages_read, details_found) VALUES (?, ?, 'rules', 1, '2026-12-18T01:00:00.000000+00:00', 3, 0)""",
                   (MEHTA_ADV, reading))


def test_runs_must_read_their_own_document_and_are_append_only(db, clock):
    milestone = _store(db, clock, MILESTONE_ADV, MILESTONE_PAGES)
    with pytest.raises(sqlite3.IntegrityError, match="text pages of a file from its own document"):
        db.execute("""INSERT INTO ipo_extraction_runs (document_id, reading_id, extractor, extractor_version, ran_at,
                        pages_read, details_found) VALUES (?, ?, 'rules', 1, '2026-12-18T01:00:00.000000+00:00', 2, 0)""",
                   (VERITAS_ADV, milestone))                   # Veritas's document, Milestone's pages
    extract(db, clock())
    for sql in ("UPDATE ipo_extraction_runs SET details_found = 0", "DELETE FROM ipo_extraction_runs"):
        with pytest.raises(sqlite3.IntegrityError, match="ipo_extraction_runs"):
            db.execute(sql)


def test_a_rules_fact_needs_a_recorded_run_but_an_owner_fact_does_not(db, clock):
    reading = _store(db, clock, VERITAS_ADV, {1: "OFFER PRICE: ₹351 PER EQUITY SHARE"})
    cols = {"issuer_id": 10, "issue_id": VERITAS_ISSUE, "document_id": VERITAS_ADV, "reading_id": reading,
            "page_index": 1, "field": "offer_price", "value": "351", "unit": "inr_per_share", "value_raw": "351",
            "quote": "OFFER PRICE: ₹351 PER EQUITY SHARE", "check_status": "verified", "extractor": "rules",
            "extractor_version": 1, "rule": "offer_price.label.v1", "extracted_at": "2026-12-18T01:00:00.000000+00:00"}
    sql = f"INSERT INTO ipo_facts ({','.join(cols)}) VALUES ({','.join('?' * len(cols))})"
    with pytest.raises(sqlite3.IntegrityError, match="belong to a recorded run"):
        db.execute(sql, tuple(cols.values()))
    db.execute(sql, tuple({**cols, "extractor": "owner", "rule": None}.values()))


def test_the_details_are_known_from_the_time_of_their_run(db, clock):
    _store(db, clock, MILESTONE_ADV, MILESTONE_PAGES)
    before = clock()
    ran = clock.advance(minutes=1)
    extract(db, ran)
    assert current_facts(db, MILESTONE_ISSUE, before) == []
    assert len(current_facts(db, MILESTONE_ISSUE, ran)) == 14
    assert "No details were known at that time." in format_details(db, MILESTONE_ISSUE, before, asked_at=True)


def test_newer_rules_replace_older_findings_from_their_run_on_and_the_past_stays_visible(db, clock, monkeypatch):
    _store(db, clock, MILESTONE_ADV, MILESTONE_PAGES)
    v1_time = clock.advance(minutes=1)
    extract(db, v1_time)
    monkeypatch.setattr(ex, "EXTRACTOR_VERSION", 2)
    monkeypatch.setattr(ex, "RULES", [r for r in ex.RULES if not r.id.startswith("bid_close_date")])
    v2_time = clock.advance(minutes=1)
    assert [r.details_found for r in extract(db, v2_time)] == [13]
    now_fields = {f["field"]: f["extractor_version"] for f in current_facts(db, MILESTONE_ISSUE, v2_time)}
    assert "bid_close_date" not in now_fields and set(now_fields.values()) == {2}
    then = {f["field"]: f["extractor_version"] for f in current_facts(db, MILESTONE_ISSUE, v1_time)}
    assert then["bid_close_date"] == 1 and set(then.values()) == {1}
    assert db.execute("SELECT count(*) FROM ipo_facts").fetchone()[0] == 14 + 13        # nothing was overwritten


def test_documents_that_disagree_are_shown_with_their_sources_and_not_used(db, clock):
    _store(db, clock, VERITAS_ADV, {2: "BID/OFFER CLOSED ON: FRIDAY, DECEMBER 11, 2026\n"})
    _store(db, clock, VERITAS_LISTING, {1: "BID/OFFER CLOSED ON: SATURDAY, DECEMBER 12, 2026\n"})   # constructed
    extract(db, clock())
    detail = details_by_field(current_facts(db, VERITAS_ISSUE, clock()))["bid_close_date"]
    assert detail.conflict and detail.agreed is None and detail.values == ("2026-12-11", "2026-12-12")
    text = format_details(db, VERITAS_ISSUE, clock())
    assert "Bids close             DOCUMENTS DISAGREE: not used" in text
    assert "Bids close: Fri 11-Dec-2026  (#10 p.2)" in text and "Bids close: Sat 12-Dec-2026  (#12 p.1)" in text
    assert "Veritas Finance Limited (see `details --issue N`)" in format_upcoming(db, clock(), 30)


def test_the_details_view_shows_values_sources_checks_and_quotes(db, clock):
    _store(db, clock, LALBABA_PROSPECTUS, LALBABA_PAGES)
    extract(db, clock())
    text = format_details(db, LALBABA_ISSUE, clock())
    for line in ("Price band             ₹400 – ₹422", "Minimum bid lot        35 shares",
                 "Bids open              Thu 10-Dec-2026", "Offer size             2,29,14,687 shares · ₹967.00 crore",
                 "Anchor offer price     -  not found",
                 "ok      fresh issue + offer for sale = offer size (shares)",
                 "ok      fresh issue + offer for sale = offer size (amount)",
                 "ok      the offer price is inside the price band",
                 "ok      dates in order: anchor bidding date < bids open <= bids close",
                 "#11 p.12 [price_band.min_max.v1]", "“Bid Lot 35 Equity Shares and in multiples of 35 Equity Shares”"):
        assert line in text, line
    assert "#11  prospectus" in text and "rules v1 read it" in text and ": 13 details" in text


def test_figures_that_do_not_add_up_are_reported_not_corrected(db, clock):
    page = X.LALBABA_P3_0.replace("16,113,744*", "16,113,745*")          # constructed: one share too many
    _store(db, clock, LALBABA_PROSPECTUS, {3: page})
    extract(db, clock())
    text = format_details(db, LALBABA_ISSUE, clock())
    assert "DIFFERS fresh issue + offer for sale = offer size (shares): 2,29,14,688 shares vs 2,29,14,687 shares" in text
    assert "Fresh issue            1,61,13,745 shares" in text


def test_reasons_are_given_when_an_issue_has_no_details(db, clock):
    _store(db, clock, MEHTA_ADV, {1: "", 2: "", 3: ""}, outcome="no_text")
    text = format_details(db, MEHTA_ISSUE, clock())
    assert "#6: no text layer (probably a scan)" in text and "#16: not downloaded" in text
    assert format_details(db, 999, clock()) is None


def test_upcoming_lists_checked_dates_in_the_window_and_issues_open_today(db, clock):
    # The test clock is 15-Dec-2026 23:31 IST. Milestone's shares start trading that day.
    _store(db, clock, MILESTONE_ADV, MILESTONE_PAGES)
    _store(db, clock, LALBABA_PROSPECTUS, LALBABA_PAGES)                        # bidding closed on 14-Dec
    _store(db, clock, VERITAS_ADV, {2: "BID/OFFER OPENS ON: MONDAY, DECEMBER 14, 2026\n"     # constructed
                                       "BID/OFFER CLOSES ON: WEDNESDAY, DECEMBER 16, 2026\n"})
    extract(db, clock())
    text = format_upcoming(db, clock(), 14)
    assert text.startswith("IPO dates from Tue 15-Dec-2026 to Tue 29-Dec-2026, from checked document details only")
    assert "#2   Milestone Gears Limited" in text and "trading starts Tue 15-Dec" in text
    assert "#5   Veritas Finance Limited  (bidding open today)" in text
    assert "Lalbaba" not in text
    assert "Not shown: 4 issue(s) with no details read from a stored document" in text
    assert "none found" in format_upcoming(db, clock.advance(days=30), 14)


def test_the_run_summary_names_each_document(db, clock):
    _store(db, clock, MILESTONE_ADV, MILESTONE_PAGES)
    text = format_runs(db, extract(db, clock()))
    assert "#7 Milestone Gears Limited (advertisement, issue #2): 14 details" in text
    assert "nothing new to read" in format_runs(db, [])
