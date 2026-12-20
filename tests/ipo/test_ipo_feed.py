"""Parsing NSE's IPO feeds: real fixtures, item identity, dates and hostile XML."""
from __future__ import annotations

import hashlib
import json
from datetime import date, datetime, timezone

import pytest

from catalystiq.ipo.watcher.feed import IpoFeedParseError, item_key, parse_ipo_feed, pub_date_of
from tests.test_xml_security import (BILLION_LAUGHS, DOCTYPE_AFTER_LONG_COMMENT, EXTERNAL_ENTITY,
                                     PARAMETER_ENTITY, PLAIN_DOCTYPE)

from .conftest import CIRCULARS_2330, FIXTURES, OFFER_2250, OFFER_2330


def test_fixtures_match_their_manifest():
    manifest = json.loads((FIXTURES / "MANIFEST.json").read_text())
    files = sorted(p.name for p in FIXTURES.glob("*.xml"))
    assert files == sorted(manifest["files"])
    for name, meta in manifest["files"].items():
        data = (FIXTURES / name).read_bytes()
        assert hashlib.sha256(data).hexdigest() == meta["sha256"], f"{name} was edited"
        assert len(data) == meta["bytes"]
        assert data.count(b"<item>") == meta["items"]


def test_offer_documents_fixture():
    feed = parse_ipo_feed(OFFER_2250.read_bytes(), "Offer_Documents")
    assert feed.feed == "Offer_Documents"
    assert feed.last_build_date_raw == "Tue, 15 Dec 2026 22:50:07 +0530"
    assert feed.last_build_date == datetime(2026, 12, 15, 17, 20, 7, tzinfo=timezone.utc)
    assert len(feed.items) == 17
    assert [i.position for i in feed.items] == list(range(17))
    blank = feed.items[0]                       # NSE's own empty item, kept as evidence
    assert (blank.title, blank.link, blank.pub_date_raw) == (None, None, None)
    assert blank.description == "has filled  for its IPO"
    assert blank.raw_item.startswith("<item>") and blank.raw_item.endswith("</item>")
    lalbaba = feed.items[2]
    assert lalbaba.title == "Lalbaba Engineering Limited"
    assert lalbaba.link == "https://nsearchives.nseindia.com/corporate/FP_INE1EEP01028_15DEC2026.pdf"
    assert lalbaba.description == "Lalbaba Engineering Limited has filled PROSP for its IPO"
    assert lalbaba.pub_date_raw == "15-Dec-2026"
    assert len({i.item_key for i in feed.items}) == 17


def test_circulars_fixture():
    feed = parse_ipo_feed(CIRCULARS_2330.read_bytes(), "Circulars")
    assert feed.last_build_date == datetime(2026, 12, 15, 18, 0, 32, tzinfo=timezone.utc)
    assert len(feed.items) == 32
    assert {i.pub_date_raw for i in feed.items} == {"Tue, 15 Dec 2026 00:00:00 +0530"}
    assert feed.items[2].title == "Listing of Equity Shares of Veritas Finance Limited (IPO)"


def test_a_rebuilt_feed_with_the_same_items_gives_the_same_keys():
    first = parse_ipo_feed(OFFER_2250.read_bytes(), "Offer_Documents")
    second = parse_ipo_feed(OFFER_2330.read_bytes(), "Offer_Documents")
    assert first.last_build_date != second.last_build_date
    assert [i.item_key for i in first.items] == [i.item_key for i in second.items]


def _one(xml_item: str, feed="Offer_Documents"):
    return parse_ipo_feed(f"<rss><channel>{xml_item}</channel></rss>", feed).items[0]


def test_item_key_ignores_whitespace_but_not_content():
    base = _one("<item><title>A Ltd</title><link>https://nsearchives.nseindia.com/x.pdf</link>"
                "<description>A Ltd has filled PROSP for its IPO </description><pubDate>15-Dec-2026</pubDate></item>")
    spaced = _one("<item><title>A Ltd\n</title><link> https://nsearchives.nseindia.com/x.pdf</link>"
                  "<description>A  Ltd has filled PROSP for its IPO</description><pubDate>15-Dec-2026</pubDate></item>")
    changed = _one("<item><title>A Ltd</title><link>https://nsearchives.nseindia.com/x.pdf</link>"
                   "<description>A Ltd has filled ADV for its IPO </description><pubDate>15-Dec-2026</pubDate></item>")
    assert base.item_key == spaced.item_key
    assert base.item_key != changed.item_key
    other_feed = parse_ipo_feed("<rss><channel><item><title>A Ltd</title><link>https://nsearchives.nseindia.com/x.pdf"
                                "</link><description>A Ltd has filled PROSP for its IPO </description><pubDate>"
                                "15-Dec-2026</pubDate></item></channel></rss>", "Circulars").items[0]
    assert other_feed.item_key != base.item_key              # the feed is part of identity


def test_item_key_is_a_sha256():
    import xml.etree.ElementTree as ET
    key = item_key("Offer_Documents", ET.fromstring("<item><title>x</title></item>"))
    assert len(key) == 64 and int(key, 16) >= 0


@pytest.mark.parametrize("raw, expected", [
    ("15-Dec-2026", date(2026, 12, 15)),
    ("Tue, 15 Dec 2026 00:00:00 +0530", date(2026, 12, 15)),   # IST date, not the UTC 14-Dec 18:30
    (None, None), ("", None), ("not a date", None),
])
def test_pub_date_of(raw, expected):
    assert pub_date_of(raw) == expected


@pytest.mark.parametrize("payload", [BILLION_LAUGHS, EXTERNAL_ENTITY, PARAMETER_ENTITY,
                                     DOCTYPE_AFTER_LONG_COMMENT, PLAIN_DOCTYPE],
                         ids=["billion_laughs", "external_entity", "parameter_entity",
                              "doctype_after_long_comment", "plain_doctype"])
def test_forbidden_xml_is_rejected(payload):
    with pytest.raises(IpoFeedParseError, match="forbidden XML construct"):
        parse_ipo_feed(payload, "Offer_Documents")


@pytest.mark.parametrize("payload, message", [
    (b"<rss><channel>", "malformed XML"),
    (b"<feed><channel/></feed>", "expected <rss>"),
    (b"<rss><nochannel/></rss>", "no <channel>"),
])
def test_unusable_documents_are_rejected(payload, message):
    with pytest.raises(IpoFeedParseError, match=message):
        parse_ipo_feed(payload, "Circulars")


def test_character_references_still_work():
    item = _one("<item><title>A &amp; B &#8377; Ltd</title></item>")
    assert item.title == "A & B ₹ Ltd"
