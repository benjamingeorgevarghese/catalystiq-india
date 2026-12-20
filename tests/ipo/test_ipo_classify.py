"""Classifier v1 and the identity rules, checked item by item against the real feeds."""
from __future__ import annotations

from datetime import date

import pytest

from catalystiq.ipo.watcher.classify import (CLASSIFIER_VERSION, DOC_CODES_V1, classify, classify_circular,
                                             classify_offer_document, official_document_link)
from catalystiq.ipo.watcher.feed import FeedItem, parse_ipo_feed
from catalystiq.ipo.watcher.identity import isin_candidates, isin_is_valid, loose_key, name_key

from .conftest import CIRCULARS_2330, OFFER_2250

# position -> (relevance, doc_type, ISIN) for every item of the real 15-Dec Offer_Documents feed
OFFER_EXPECTED = {
    0: ("malformed", None, None),
    1: ("not_ipo", None, None),                                        # Reliance commercial paper
    2: ("ipo_document", "prospectus", "INE1EEP01028"),                 # Lalbaba Engineering
    3: ("ipo_document", "advertisement", "INE448U01011"),              # Veritas Finance
    4: ("ipo_document", "prospectus", "INE563X01029"),                 # Social Worth Technologies
    5: ("ipo_document", "advertisement", "INE732W01014"),              # InCred Holdings
    6: ("not_ipo", None, None),                                        # Reliance commercial paper
    7: ("ipo_document", "advertisement", "INE1V5E01021"),              # Milestone Gears
    8: ("not_ipo", None, None),                                        # HDFC Securities commercial paper
    9: ("not_ipo", None, None),                                        # Godrej Properties commercial paper
    10: ("ipo_document", "advertisement", "INE1FZX01016"),             # Mehta Hitech Industries
    11: ("not_ipo", None, None),                                       # SIDBI trust deed
    12: ("ipo_document", "draft_offer_document", None),                # Ask Food And Beverages
    13: ("ipo_document", "draft_offer_document", None),                # Doit Industries
    14: ("ipo_document", "draft_offer_document", None),                # Datasoft Computer Services
    15: ("ipo_document", "draft_offer_document", None),                # Sahanaratnabh
    16: ("ipo_document", "draft_offer_document", None),                # Kasliwal Projects
}

# position -> (circular kind, board, company) for the IPO items of the real 15-Dec Circulars feed
CIRCULARS_EXPECTED = {
    2: ("listing", "mainboard", "Veritas Finance Limited"),
    3: ("trade_for_trade", "mainboard", "Mehta Hitech Industries Limited"),
    9: ("listing", "mainboard", "InCred Holdings Limited"),
    13: ("listing", "sme", "Aditya Creative Ornaments Limited"),
    27: ("listing", "mainboard", "InCred Holdings Limited"),
    28: ("listing", "mainboard", "Veritas Finance Limited"),
}


def test_classifier_version_and_codes_are_pinned():
    # Changing a rule means bumping the version; old classifications are kept, new ones added.
    assert CLASSIFIER_VERSION == 1
    assert DOC_CODES_V1 == {"DP_DRHP": "draft_offer_document", "PROSP": "prospectus", "ADV": "advertisement"}


def test_every_real_offer_document_item():
    items = parse_ipo_feed(OFFER_2250.read_bytes(), "Offer_Documents").items
    got = {}
    for item in items:
        c = classify("Offer_Documents", item)
        got[item.position] = (c.relevance, c.doc_type, c.isin)
        if c.relevance == "ipo_document":
            assert c.company_name == item.title and c.name_key == name_key(item.title)
            assert c.pub_date is not None and c.flags == ()
    assert got == OFFER_EXPECTED
    malformed = classify("Offer_Documents", items[0])
    assert [f.flag for f in malformed.flags] == ["malformed_item"]


def test_every_real_circular_item():
    items = parse_ipo_feed(CIRCULARS_2330.read_bytes(), "Circulars").items
    got = {}
    for item in items:
        c = classify("Circulars", item)
        assert c.pub_date == date(2026, 12, 15)
        if c.relevance == "ipo_circular":
            got[item.position] = (c.circular_kind, c.board, c.company_name)
        else:
            assert c.relevance == "not_ipo"
    assert got == CIRCULARS_EXPECTED


def _item(title=None, link=None, description=None, pub_date="15-Dec-2026"):
    return FeedItem(position=0, raw_item="<item/>", title=title, link=link, description=description,
                    pub_date_raw=pub_date, item_key="k" * 64)


NSE = "https://nsearchives.nseindia.com/corporate/"


def test_filed_spelling_and_case_are_accepted():
    c = classify_offer_document(_item("A Limited", NSE + "a.pdf", "A Limited HAS FILED prosp for its ipo"))
    assert (c.relevance, c.doc_type, c.doc_type_raw) == ("ipo_document", "prospectus", "PROSP")


def test_unknown_document_code_is_kept_and_flagged():
    c = classify_offer_document(_item("A Limited", NSE + "a.pdf", "A Limited has filled RHP_X for its IPO"))
    assert (c.relevance, c.doc_type, c.doc_type_raw) == ("ipo_document", "other_ipo_document", "RHP_X")
    assert [f.flag for f in c.flags] == ["unknown_document_code"]


def test_title_wins_and_a_different_description_name_is_noted():
    c = classify_offer_document(_item("Alpha Limited", NSE + "a.pdf", "Alfa Ltd has filled ADV for its IPO"))
    assert c.company_name == "Alpha Limited"
    assert any("differently" in r for r in c.reasons)


def test_description_company_is_used_when_the_title_is_missing():
    c = classify_offer_document(_item(None, NSE + "a.pdf", "Beta Limited has filled ADV for its IPO"))
    assert (c.relevance, c.company_name, c.name_key) == ("ipo_document", "Beta Limited", "BETA LTD")


def test_bad_check_digit_isin_is_flagged_not_used():
    c = classify_offer_document(_item("A Limited", NSE + "FP_INE1EEP01029_15DEC2026.pdf",
                                      "A Limited has filled PROSP for its IPO"))
    assert c.isin is None
    assert [f.flag for f in c.flags] == ["invalid_isin"]


def test_links_off_the_nse_archive_are_flagged():
    for link in ["https://example.com/FP_INE1EEP01028.pdf", "http://nsearchives.nseindia.com/corporate/a.pdf"]:
        c = classify_offer_document(_item("A Limited", link, "A Limited has filled PROSP for its IPO"))
        assert c.relevance == "ipo_document"
        assert "unexpected_link_host" in [f.flag for f in c.flags]


def test_unparsed_pub_date_is_flagged():
    c = classify_offer_document(_item("A Limited", NSE + "a.pdf", "A Limited has filled ADV for its IPO",
                                      pub_date="sometime"))
    assert c.pub_date is None
    assert [f.flag for f in c.flags] == ["unparsed_pub_date"]


def test_non_ipo_offer_documents():
    c = classify_offer_document(_item("Reliance Industries Limited", NSE + "CP_NI_RIL_INE002A14MJ7_151226.zip",
                                      "CP-NI-Disclosure Document-INE002A14MJ7 RIL CP 16/03/27"))
    assert (c.relevance, c.isin, c.doc_type) == ("not_ipo", None, None)


@pytest.mark.parametrize("title, expected", [
    ("Listing of Equity Shares of Alpha Limited (IPO)", ("listing", "mainboard", "Alpha Limited")),
    ("Listing of Equity Shares of Alpha Limited (SME IPO)", ("listing", "sme", "Alpha Limited")),
    ("listing of equity shares of Alpha Limited(ipo)", ("listing", "mainboard", "Alpha Limited")),
    ("Trade for Trade - Alpha Limited (SME IPO)", ("trade_for_trade", "sme", "Alpha Limited")),
    ("Trade for Trade-Alpha Limited (IPO)", ("trade_for_trade", "mainboard", "Alpha Limited")),
])
def test_ipo_circular_titles(title, expected):
    c = classify_circular(_item(title, NSE + "CML1.pdf", pub_date="Tue, 15 Dec 2026 00:00:00 +0530"))
    assert (c.circular_kind, c.board, c.company_name) == expected


@pytest.mark.parametrize("title", [
    "Listing of further issues of securities",
    "Listing of Public Issue of Secured, Rated, Listed, Redeemable, Non-Convertible Debentures of X Limited",
    "Listing of units issued by X AMC Limited (X ETF - Growth)",
    "Trade for Trade - X Limited",
    "Listing of Equity Shares of X Limited (Rights Issue)",
])
def test_other_circulars_are_not_ipo(title):
    assert classify_circular(_item(title, NSE + "CML1.pdf")).relevance == "not_ipo"


def test_empty_items_are_malformed_in_both_feeds():
    for fn in (classify_offer_document, classify_circular):
        c = fn(_item(None, None, None, pub_date=None))
        assert c.relevance == "malformed"
        assert [f.flag for f in c.flags] == ["malformed_item"]


def test_unknown_feed_is_refused():
    with pytest.raises(ValueError, match="no classifier"):
        classify("Online_announcements", _item("A"))


def test_official_document_link():
    assert official_document_link(NSE + "a.pdf")
    assert official_document_link(" " + NSE + "a.pdf ")
    for bad in [None, "", "http://nsearchives.nseindia.com/a.pdf", "https://www.nseindia.com/api/x",
                "https://nsearchives.nseindia.com.evil.example/a.pdf", "ftp://nsearchives.nseindia.com/a"]:
        assert not official_document_link(bad)


@pytest.mark.parametrize("name, key", [
    ("Kwality Wall's (India) Limited", "KWALITY WALLS INDIA LTD"),
    ("Hdfc Securities Limited", "HDFC SECURITIES LTD"),
    ("HDFC SECURITIES LTD.", "HDFC SECURITIES LTD"),
    ("A & B Private Limited", "A AND B PVT LTD"),
    ("  ", None), (None, None),
])
def test_name_key(name, key):
    assert name_key(name) == key


def test_loose_key_catches_spacing_and_suffix_differences():
    assert loose_key(name_key("Social Worth Technologies Limited")) == loose_key(name_key("SocialWorth Technologies"))


@pytest.mark.parametrize("isin", ["INE1EEP01028", "INE448U01011", "INE563X01029", "INE732W01014",
                                  "INE1V5E01021", "INE1FZX01016", "INE002A14MJ7", "INE002A01018"])
def test_real_isins_pass_the_check_digit(isin):
    assert isin_is_valid(isin)


@pytest.mark.parametrize("isin", ["INE002A01019", "INE1EEP0102", "ine1eep01028", "", None, "INE1EEP01028X"])
def test_bad_isins_fail(isin):
    assert not isin_is_valid(isin)


def test_isin_candidates_come_from_the_file_name_only():
    assert isin_candidates(NSE + "FP_INE1EEP01028_15DEC2026.pdf") == ["INE1EEP01028"]
    assert isin_candidates("https://nsearchives.nseindia.com/INE1EEP01028/a.pdf") == []
    assert isin_candidates(NSE + "AD_IPO_8112_14122026145121.zip") == []
    assert isin_candidates(NSE + "US0378331005.pdf") == []
    assert isin_candidates(None) == []
