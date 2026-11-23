from datetime import timedelta

import pytest

from catalystiq.collectors.nse_announcements.parser import (
    FeedParseError, extract_category, parse_feed, parse_item_timestamp)
from tests.conftest import SAMPLE_RSS


def test_timestamp_is_ist_and_preserved():
    dt = parse_item_timestamp("23-Nov-2026 10:47:09")
    assert dt.utcoffset() == timedelta(hours=5, minutes=30)
    assert (dt.hour, dt.minute, dt.second) == (10, 47, 9)


@pytest.mark.parametrize("raw", [None, "", "  ", "garbage", "2026-13-45"])
def test_bad_timestamp_gives_none_not_a_guess(raw):
    assert parse_item_timestamp(raw) is None


def test_extract_category():
    assert extract_category("text |SUBJECT: Declaration of NAV") == "Declaration of NAV"
    assert extract_category("Board Meeting Intimation |Meeting Date: 26-Nov-2026") is None
    assert extract_category(None) is None


def test_parse_sample_feed():
    pf = parse_feed(SAMPLE_RSS, "Online_announcements")
    assert len(pf.items) == 3 and len(pf.rejected) == 1
    first, nav, board = pf.items
    assert first.company_name == "Divgi Torqtransfer Systems Limited"
    assert first.category == "Updates" and first.symbol is None
    assert first.published_at_raw == "23-Nov-2026 10:47:02"
    assert nav.link is None                       # empty <link/> stays None
    assert board.published_at is None             # unparseable -> None...
    assert board.published_at_raw == "not a date"  # ...but raw kept
    assert pf.last_build_date.utcoffset() == timedelta(hours=5, minutes=30)


@pytest.mark.parametrize("bad", [b"<rss><channel>", b"<html/>", b"<rss/>"])
def test_non_rss_or_malformed_raises(bad):
    with pytest.raises(FeedParseError):
        parse_feed(bad, "x")


def test_entity_declarations_refused():
    evil = b'<!DOCTYPE r [<!ENTITY a "aaaa">]><rss><channel/></rss>'
    with pytest.raises(FeedParseError):
        parse_feed(evil, "x")
