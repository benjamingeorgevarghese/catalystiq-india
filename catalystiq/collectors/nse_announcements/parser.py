"""Pure XML -> Announcement parsing. No network, no database.

Rules (per the project brief): never invent data. A missing field becomes
None; an item with neither company name nor description is rejected and
reported rather than stored.

XML safety: parsing goes through defusedxml with DTDs, entity declarations
and external references all forbidden. RSS never needs any of them, so any
document containing one is rejected outright (this covers XXE, external DTD
fetches and entity-expansion "billion laughs"). Decompression bombs are a
different threat, handled by the size limits in http_client.py.
"""
from __future__ import annotations

import re
import xml.etree.ElementTree as ET
from dataclasses import dataclass
from datetime import date, datetime
from email.utils import parsedate_to_datetime
from zoneinfo import ZoneInfo

from defusedxml import DefusedXmlException
from defusedxml.ElementTree import fromstring as safe_fromstring

from catalystiq import config
from .models import Announcement, ParsedFeed

IST = ZoneInfo(config.EXCHANGE_TZ)

# Bump when parsing/derivation logic changes; stored per row so old rows can be
# re-derived deliberately (never silently). 1 = Step 1 parser, 2 = + attributes,
# clean title, timestamp format name.
PARSER_VERSION = 2

# Every pubDate shape seen in the 23-feed audit (plus two date-only shapes
# kept for safety). Naive values are NSE exchange time (IST). Precision is
# what the *source* states; we never add seconds or times it didn't give.
#   (format name, strptime pattern, precision)
_FORMATS: list[tuple[str, str, str]] = [
    ("dmy_hms",       "%d-%b-%Y %H:%M:%S", "second"),  # 23-Nov-2026 10:47:09 (most feeds)
    ("dmy_hm_dot_s",  "%d-%b-%Y %H:%M.%S", "second"),  # 24-MAY-2025 22:28.31 (Related_Party_Trans)
    ("dmy_hm",        "%d-%b-%Y %H:%M",    "minute"),  # 20-Nov-2026 18:34 (SAST, Share_Transfers)
    ("ymd_hms",       "%Y-%m-%d %H:%M:%S", "second"),  # 2026-11-20 18:59:25 (Daily_Buyback)
    ("ymd_hm",        "%Y-%m-%d %H:%M",    "minute"),
    ("dmy_date",      "%d-%b-%Y",          "date"),
    ("ymd_date",      "%Y-%m-%d",          "date"),
]
_RFC_HAS_SECONDS = re.compile(r"\d{1,2}:\d{2}:\d{2}")
_SUBJECT_RE = re.compile(r"(?:^|\|)\s*SUBJECT\s*:\s*(.+?)\s*$", re.IGNORECASE | re.DOTALL)
# A "|KEY: value" key: short, starts with a letter, no sentence punctuation.
_KEY_RE = re.compile(r"^\s*([A-Za-z][A-Za-z0-9 ()/&.'_-]{0,59}?)\s*:\s*(.*?)\s*$", re.DOTALL)
_TITLE_EXDATE_RE = re.compile(r"^(.*?)\s+-\s+(Ex-Date)\s*:\s*(.+?)\s*$", re.IGNORECASE)


class FeedParseError(Exception):
    """The document is not usable XML / not an RSS feed."""


@dataclass(frozen=True)
class ParsedTimestamp:
    value: datetime | date      # tz-aware datetime (IST) or a plain date
    precision: str              # 'second' | 'minute' | 'date'
    format: str                 # which known source format matched


def parse_timestamp(raw: str | None) -> ParsedTimestamp | None:
    """Parse any known NSE timestamp shape; None if it fits none of them.

    Unknown shapes are NOT guessed at: they return None and the caller keeps
    the raw string. Date-only inputs return a `date` (no invented midnight).
    """
    if not raw or not raw.strip():
        return None
    text = " ".join(raw.split())
    for name, pattern, precision in _FORMATS:
        try:
            dt = datetime.strptime(text, pattern)
        except ValueError:
            continue
        if precision == "date":
            return ParsedTimestamp(dt.date(), precision, name)
        return ParsedTimestamp(dt.replace(tzinfo=IST), precision, name)
    try:
        dt = parsedate_to_datetime(text)          # RFC-822, e.g. lastBuildDate
    except (TypeError, ValueError, IndexError):
        return None
    precision = "second" if _RFC_HAS_SECONDS.search(text) else "minute"
    return ParsedTimestamp(dt if dt.tzinfo else dt.replace(tzinfo=IST), precision, "rfc822")


def parse_item_timestamp(raw: str | None) -> datetime | date | None:
    """Backward-compatible helper: just the parsed value (or None)."""
    ts = parse_timestamp(raw)
    return ts.value if ts else None


def extract_category(description: str | None) -> str | None:
    """Return the text after 'SUBJECT:' (at the start or after a '|'), else None.

    Descriptions look like 'Body text |SUBJECT: Updates' or, in the buyback
    feed, 'SUBJECT : Daily Buy-Back ...'. Other keys are not categories.
    """
    if not description:
        return None
    m = _SUBJECT_RE.search(description)
    return (m.group(1).strip() or None) if m else None


def extract_attributes(text: str | None) -> list[list[str | None]]:
    """Split NSE's pipe-delimited text into an ordered list of [key, value].

    Lossless by design: order and duplicate keys are kept, and a segment that
    doesn't look like 'KEY: value' is kept whole with key None. Values are
    copied verbatim (only surrounding whitespace trimmed); nothing is
    normalised or interpreted. The original text is always stored as well,
    so a mis-split can never lose information.

    'SERIES:EQ |PURPOSE:DIVIDEND' -> [['SERIES','EQ'], ['PURPOSE','DIVIDEND']]
    'SYM|Name|Original'           -> [[None,'SYM'], [None,'Name'], [None,'Original']]
    """
    if not text or not text.strip():
        return []
    pairs: list[list[str | None]] = []
    for segment in text.split("|"):
        if not segment.strip():
            continue
        m = _KEY_RE.match(segment)
        if m and len(m.group(1).split()) <= 8:
            pairs.append([m.group(1).strip(), m.group(2)])
        else:
            pairs.append([None, segment.strip()])
    return pairs


def split_title(title: str | None) -> tuple[str | None, list[list[str | None]]]:
    """Separate the company name from data NSE appends to some titles.

    Only the shape observed in the audit is handled (Corporate_action):
      'Zee Entertainment Enterprises Limited - Ex-Date: 25-Nov-2026'
        -> ('Zee Entertainment Enterprises Limited', [['Ex-Date', '25-Nov-2026']])
    Anything else is returned unchanged. The raw title is always kept by the
    caller; this function only offers a cleaner name for later mapping.
    """
    if not title:
        return title, []
    m = _TITLE_EXDATE_RE.match(title)
    if not m:
        return title, []
    return m.group(1).strip(), [[m.group(2), m.group(3)]]


def _text(el: ET.Element | None) -> str | None:
    if el is None or el.text is None:
        return None
    value = el.text.strip()
    return value or None


def parse_feed(content: bytes | str, source_feed: str) -> ParsedFeed:
    """Parse an RSS document into announcements.

    Raises FeedParseError for malformed XML, a non-RSS root, or any
    DTD / entity / external-reference construct.
    """
    data = content.encode("utf-8") if isinstance(content, str) else content
    try:
        root = safe_fromstring(data, forbid_dtd=True, forbid_entities=True,
                               forbid_external=True)
    except DefusedXmlException as exc:
        raise FeedParseError(f"forbidden XML construct: {type(exc).__name__}") from exc
    except ET.ParseError as exc:
        raise FeedParseError(f"malformed XML: {exc}") from exc
    if root.tag.lower() != "rss":
        raise FeedParseError(f"root element is <{root.tag}>, expected <rss>")
    channel = root.find("channel")
    if channel is None:
        raise FeedParseError("no <channel> element")

    built = parse_timestamp(_text(channel.find("lastBuildDate")))
    result = ParsedFeed(
        last_build_date=built.value if built and isinstance(built.value, datetime) else None)

    for item in channel.findall("item"):
        company = _text(item.find("title"))
        description = _text(item.find("description"))
        if company is None and description is None:
            result.rejected.append("item has neither title nor description")
            continue
        raw_ts = _text(item.find("pubDate"))
        ts = parse_timestamp(raw_ts)
        clean, title_attrs = split_title(company)
        result.items.append(Announcement(
            title_raw=company,             # verbatim <title>
            description=description,
            link=_text(item.find("link")),
            published_at=ts.value if ts else None,
            published_at_raw=raw_ts,
            published_precision=ts.precision if ts else None,
            published_format=ts.format if ts else None,
            source_feed=source_feed,
            category=extract_category(description),
            company_name_clean=clean,
            attributes=tuple(tuple(p) for p in extract_attributes(description)),
            title_attributes=tuple(tuple(p) for p in title_attrs),
            feed_symbol=None,   # not present in NSE RSS; never guessed
            raw_item=ET.tostring(item, encoding="unicode").strip(),
        ))
    return result
