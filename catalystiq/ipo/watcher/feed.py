"""Parse the Offer_Documents and Circulars RSS feeds. Pure code: no network, no database.

XML safety is the same as the announcement collector's parser: defusedxml with DTDs,
entity declarations and external references all forbidden. Size limits are enforced
earlier, by the shared HTTP fetcher.

Every item is kept as evidence, including empty or odd ones. Deciding what an item
means is the classifier's job, not the parser's.
"""
from __future__ import annotations

import hashlib
import json
import xml.etree.ElementTree as ET
from dataclasses import dataclass
from datetime import date, datetime, timezone

from defusedxml import DefusedXmlException
from defusedxml.ElementTree import fromstring as safe_fromstring

from catalystiq.collectors.nse_announcements.parser import parse_timestamp
from catalystiq.ipo import config

# Bump only with a migration that re-keys stored items: the key is part of item identity.
ITEM_KEY_VERSION = 1


class IpoFeedParseError(Exception):
    """The document is not usable XML, not an RSS feed, or uses a forbidden XML construct."""


@dataclass(frozen=True)
class FeedItem:
    position: int               # 0-based order in the feed (NSE lists newest first)
    raw_item: str               # the <item> element, re-serialised
    title: str | None
    link: str | None
    description: str | None
    pub_date_raw: str | None
    item_key: str               # SHA-256 identity of the item's content (see item_key())


@dataclass(frozen=True)
class ParsedIpoFeed:
    feed: str
    last_build_date_raw: str | None
    last_build_date: datetime | None     # UTC
    items: tuple[FeedItem, ...]


def _text(el: ET.Element | None) -> str | None:
    if el is None or el.text is None:
        return None
    value = el.text.strip()
    return value or None


def _norm(text: str | None) -> str:
    return " ".join(text.split()) if text else ""


def item_key(feed: str, item: ET.Element) -> str:
    """Identity of an item's content: every child's tag, attributes and whitespace-normalised text.

    Whitespace-only differences (NSE often ends titles with a newline) give the same key.
    Any real change to any field gives a new key, so the item is stored again as new evidence.
    """
    parts = [[child.tag, sorted(child.attrib.items()), _norm(child.text)] for child in item]
    payload = json.dumps([ITEM_KEY_VERSION, feed, parts], ensure_ascii=False, separators=(",", ":"))
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


def pub_date_of(raw: str | None) -> date | None:
    """The calendar date (IST) a pubDate states, or None if it is empty or not a known shape.

    Offer_Documents gives a date ("15-Dec-2026"). Circulars gives an RFC-822 time that is
    always 00:00:00 ("Tue, 15 Dec 2026 00:00:00 +0530"), so only its date carries meaning.
    """
    ts = parse_timestamp(raw)
    if ts is None:
        return None
    value = ts.value
    return value.astimezone(config.EXCHANGE_TZ).date() if isinstance(value, datetime) else value


def parse_ipo_feed(content: bytes | str, feed: str) -> ParsedIpoFeed:
    data = content.encode("utf-8") if isinstance(content, str) else content
    try:
        root = safe_fromstring(data, forbid_dtd=True, forbid_entities=True, forbid_external=True)
    except DefusedXmlException as exc:
        raise IpoFeedParseError(f"forbidden XML construct: {type(exc).__name__}") from exc
    except ET.ParseError as exc:
        raise IpoFeedParseError(f"malformed XML: {exc}") from exc
    if root.tag.lower() != "rss":
        raise IpoFeedParseError(f"root element is <{root.tag}>, expected <rss>")
    channel = root.find("channel")
    if channel is None:
        raise IpoFeedParseError("no <channel> element")

    built_raw = _text(channel.find("lastBuildDate"))
    built = parse_timestamp(built_raw)
    built_at = (built.value.astimezone(timezone.utc)
                if built and isinstance(built.value, datetime) else None)
    items = tuple(
        FeedItem(position=i,
                 raw_item=ET.tostring(el, encoding="unicode").strip(),
                 title=_text(el.find("title")),
                 link=_text(el.find("link")),
                 description=_text(el.find("description")),
                 pub_date_raw=_text(el.find("pubDate")),
                 item_key=item_key(feed, el))
        for i, el in enumerate(channel.findall("item")))
    return ParsedIpoFeed(feed=feed, last_build_date_raw=built_raw, last_build_date=built_at, items=items)
