"""Step B rules, tested against short excerpts of the real documents' page text."""
from __future__ import annotations

from decimal import Decimal

import pytest

from catalystiq.ipo.docs import extract
from catalystiq.ipo.docs.extract import FRONT_PAGES, canonical, find_details
from catalystiq.ipo.docs.quotes import check_quote
from catalystiq.ipo.docs.views import indian_grouping, value_text

from . import excerpts as X


def _found(text: str, page: int = 1) -> dict[str, tuple[str, str]]:
    """field -> (value, raw text of the value) for one page of text."""
    found = find_details([(page, text)])
    out = {}
    for f in found:
        assert f.field not in out, f"two values for {f.field} on one excerpt"
        out[f.field] = (f.value, f.value_raw)
    return out


EXPECTED = [
    # (excerpt, field, canonical value, the page's own text for the value)
    (X.MILESTONE_P1_0, "board", "mainboard", "MAIN BOARD"),
    (X.MILESTONE_P1_1, "listing_date", "2026-12-15", "Tuesday, December 15, 2026"),
    (X.MILESTONE_P1_1, "offer_shares", "43918915", "43,918,915"),
    (X.MILESTONE_P1_1, "offer_amount", "9750000000", "9,750.00"),
    (X.MILESTONE_P1_1, "offer_price", "222", "222.00"),
    (X.MILESTONE_P1_1, "fresh_issue_shares", "36036036", "36,036,036"),
    (X.MILESTONE_P1_1, "fresh_issue_amount", "8000000000", "8,000.00"),
    (X.MILESTONE_P1_1, "ofs_shares", "7882879", "7,882,879"),
    (X.MILESTONE_P1_1, "ofs_amount", "1750000000", "1,750.00"),
    (X.MILESTONE_P1_2, "face_value", "2", "2"),                       # '`2': the rupee sign as a backtick
    (X.MILESTONE_P1_3, "anchor_offer_price", "222", "222"),
    (X.MILESTONE_P1_3, "offer_price", "222", "222"),
    (X.MILESTONE_P2_2, "anchor_bid_date", "2026-12-07", "MONDAY, DECEMBER 7, 2026"),
    (X.MILESTONE_P2_2, "bid_open_date", "2026-12-08", "TUESDAY, DECEMBER 8, 2026"),
    (X.MILESTONE_P2_2, "bid_close_date", "2026-12-10", "THURSDAY, DECEMBER 10, 2026"),
    (X.INCRED_P1_1, "fresh_issue_shares", "57747941", "57,747,941"),  # no face value in this wording
    (X.INCRED_P1_1, "ofs_amount", "7440490000", "7,440.49"),          # '("OFFERED SHARES") AGGREGATING TO'
    (X.INCRED_P1_1, "offer_price", "130", "130.00"),
    (X.INCRED_P2_1, "anchor_bid_date", "2026-12-08", "TUESDAY, DECEMBER 8, 2026"),
    (X.INCRED_P2_1, "bid_open_date", "2026-12-09", "WEDNESDAY, DECEMBER 9, 2026"),
    (X.VERITAS_P1_1, "listing_date", "2026-12-16", "December 16, 2026"),
    (X.SOCIAL_WORTH_P1_0, "board", "mainboard", "6(1)"),
    (X.SOCIAL_WORTH_P2_0, "face_value", "5", "5"),
    (X.SOCIAL_WORTH_P3_0, "offer_shares", "79263290", "79,263,290"),  # '79,263,290*^': footnote marks
    (X.SOCIAL_WORTH_P3_0, "fresh_issue_amount", "7500000000", "7,500"),
    (X.SOCIAL_WORTH_P3_0, "offer_price", "179", "179"),
    (X.SOCIAL_WORTH_P10_0, "min_bid_lot", "83", "83"),
    (X.SOCIAL_WORTH_P13_1, "price_band_low", "170", "170"),          # '(i.e., the Floor Price)'
    (X.SOCIAL_WORTH_P13_1, "price_band_high", "179", "179"),
    (X.LALBABA_P2_0, "anchor_bid_date", "2026-12-09", "Wednesday, \nDecember 9, \n2026"),   # a table over lines
    (X.LALBABA_P2_0, "bid_open_date", "2026-12-10", "Thursday, December 10, \n2026"),
    (X.LALBABA_P2_0, "bid_close_date", "2026-12-14", "Monday, December \n14, 2026"),
    (X.LALBABA_P3_0, "ofs_shares", "6800943", "6,800,943"),            # 'OF FACE VALUE ₹ 5 EACH' (no 'of')
    (X.LALBABA_P3_0, "offer_price", "422", "422"),
    (X.LALBABA_P9_0, "min_bid_lot", "35", "35"),
    (X.LALBABA_P12_0, "price_band_low", "400", "400"),
    (X.LALBABA_P12_0, "price_band_high", "422", "422"),
]


@pytest.mark.parametrize("text,field,value,raw", EXPECTED)
def test_each_rule_reads_the_real_wording(text, field, value, raw):
    assert _found(text).get(field) == (value, raw)


def test_every_rule_is_exercised_by_a_real_excerpt():
    used = {f.rule for text in {e[0] for e in EXPECTED} for f in find_details([(1, text)])}
    assert used == {r.id for r in extract.RULES}


def test_the_quote_is_the_page_s_own_text_and_passes_the_page_check():
    for text in {e[0] for e in EXPECTED}:
        for f in find_details([(1, text)]):
            assert f.quote in text and f.value_raw in f.quote          # character for character
            assert check_quote(f.quote, text).found


def test_anchor_investor_lines_are_not_taken_for_the_offer():
    only_anchor = "ANCHOR INVESTOR OFFER PRICE: ₹351 PER EQUITY SHARE OF FACE VALUE OF ₹10 EACH\n"
    assert set(_found(only_anchor)) == {"anchor_offer_price", "face_value"}
    dates = "ANCHOR INVESTOR BID/OFFER OPENED AND CLOSED ON: TUESDAY, DECEMBER 8, 2026\n"
    assert set(_found(dates)) == {"anchor_bid_date"}


def test_a_seller_s_own_part_is_not_taken_for_the_whole_offer_for_sale():
    assert "ofs_shares" not in _found(X.LALBABA_P3_SELLERS)


def test_sentences_that_only_resemble_a_detail_give_nothing():
    assert _found(X.SOCIAL_WORTH_P1_EMPLOYEE_DISCOUNT) == {}     # '₹17.00 per Equity Share of face value of ₹5'
    assert _found(X.LALBABA_P2_FOOTNOTE) == {}                  # 'Anchor Investor Bidding Date was one Working Day'


@pytest.mark.parametrize("text", [
    # Constructed, not from a stored document: placeholders as red herring prospectuses print them.
    "INITIAL PUBLIC OFFERING OF UP TO [●] EQUITY SHARES OF FACE VALUE OF ₹ 5 EACH AGGREGATING UP TO ₹ [●] MILLION",
    "Price band of a minimum price of ₹[●] per Equity Share (Floor Price) and the maximum price of ₹[●] per "
    "Equity Share",
    "BID/OFFER OPENS ON [●]",
    "Bid Lot [●] Equity Shares and in multiples of [●] Equity Shares thereafter",
])
def test_placeholders_never_become_values(text):
    assert _found(text) == {}


@pytest.mark.parametrize("text", [
    "Price band of a minimum price of ₹ 450 per Equity Share (Floor Price) and the maximum price of ₹ 422 per "
    "Equity Share",                                                      # lowest above highest
    "Bid Lot 35 Equity Shares and in multiples of 40 Equity Shares thereafter",     # the two numbers differ
    "BID/OFFER OPENED ON Monday, February 31, 2026",                     # no such day
])
def test_inconsistent_wording_gives_nothing(text):
    assert _found(text) == {}


def test_amounts_are_scaled_only_by_the_unit_the_page_states():
    for scale, value in (("MILLION", "15000000"), ("CRORE", "150000000"), ("LAKHS", "1500000")):
        text = f"A FRESH ISSUE OF 1,00,000 EQUITY SHARES AGGREGATING TO ₹ 15.00 {scale} BY OUR COMPANY"
        assert _found(text)["fresh_issue_amount"] == (value, "15.00")


def test_only_the_front_pages_are_read_and_the_board_only_on_the_first_five():
    lot = "Bid Lot 35 Equity Shares and in multiples of 35 Equity Shares thereafter"
    assert [f.page_index for f in find_details([(FRONT_PAGES, lot)])] == [FRONT_PAGES]
    assert find_details([(FRONT_PAGES + 1, lot)]) == []
    assert find_details([(6, X.MILESTONE_P1_0)]) == []


def test_each_value_is_kept_once_at_its_first_page_and_a_different_value_is_kept_too():
    pages = [(2, X.MILESTONE_P2_2), (3, X.MILESTONE_P2_2),
             (4, X.MILESTONE_P2_2.replace("DECEMBER 10, 2026", "DECEMBER 11, 2026"))]
    closes = [(f.value, f.page_index) for f in find_details(pages) if f.field == "bid_close_date"]
    assert closes == [("2026-12-10", 2), ("2026-12-11", 4)]


def test_numbers_are_stored_in_one_canonical_form():
    assert [canonical(Decimal(x)) for x in ("222.00", "0.50", "7500", "14183.930")] == ["222", "0.5", "7500",
                                                                                        "14183.93"]


def test_values_are_shown_in_indian_units():
    assert indian_grouping(22914687) == "2,29,14,687" and indian_grouping(999) == "999"
    assert indian_grouping(100000) == "1,00,000"
    assert value_text("offer_amount", "9670000000") == "₹967.00 crore"
    assert value_text("bid_open_date", "2026-12-10") == "Thu 10-Dec-2026"
    assert value_text("min_bid_lot", "35") == "35 shares"
