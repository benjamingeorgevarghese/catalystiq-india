"""IPOs about to open, from BSE's official Notices feed.

An IPO's big ("anchor") investors bid one working day before it opens to everyone, and that evening BSE publishes
"Public issue of <company> - Allocation to Anchor Investor". So the notice means: bidding opens on the next working
day. NSE's feeds give no such signal (see Known limits in the README).

How well it works: from 15 to 21 Dec 2026 BSE published 11 of these, and all 11 IPOs opened on the next working day.
What it misses: IPOs without anchor investors, and small ones listed only on NSE (3 of the 9 open on 22 Dec).

BSE offers this feed to feed readers (https://www.bseindia.com/rss-feed); its terms allow no other automatic
collection. So this module reads that one feed about once an hour, keeps only the IPO notices it alerts on, and never
downloads the notices themselves. The feed lists the current day (IST) and starts over at midnight, so the evening's
notices are seen only while the Mac is awake.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, replace
from datetime import date, datetime, time, timedelta, timezone
from email.utils import parsedate_to_datetime
from xml.etree.ElementTree import Element, ParseError

from defusedxml import DefusedXmlException
from defusedxml.ElementTree import fromstring

from catalystiq.collectors.nse_announcements.http_client import FeedFetchError
from catalystiq.viewer.queries import IST

from . import rules as R
from .holdings import name_key

FEED_URL = "https://www.bseindia.com/data/xml/notices.xml"
EVERY = timedelta(minutes=55)                 # about once an hour, whichever quarter hour the schedule runs on
LAST_LOOK = time(23, 45)                      # and once more before the feed starts over
REST_HOURS = (1, 2, 4, 6)                     # after BSE refuses three times in a row, and each time after that
REFUSED = (403, 429)
_ANCHOR = re.compile(r"\s*public issue of\s+(?P<company>.+?)[\s.]*[-–—]\s*allocation to anchor investor", re.IGNORECASE)
_NUMBER = re.compile(r"/(\d{8})-\d+/")


class FeedError(Exception):
    """BSE answered, but not with a feed this module can read."""


@dataclass(frozen=True)
class Opening:
    company: str
    anchors_on: date                          # the day its big investors were given shares
    link: str | None = None

    @property
    def opens(self) -> date:
        """The next weekday. Market holidays are not known here, so the alert says so."""
        d = self.anchors_on + timedelta(days=1)
        while d.weekday() >= 5:
            d += timedelta(days=1)
        return d


@dataclass(frozen=True)
class FeedState:
    """How reading the feed has gone; kept between runs."""
    tried_at: datetime | None = None
    ok_at: datetime | None = None
    failures: int = 0                         # in a row
    refusals: int = 0                         # in a row, HTTP 403 or 429
    problem: str | None = None


def _anchor_day(item: Element, link: str) -> date | None:
    """The IST day of the notice. One published after midnight belongs to the evening before."""
    try:
        at = parsedate_to_datetime(item.findtext("pubDate") or "")
        return ((at if at.tzinfo else at.replace(tzinfo=timezone.utc)).astimezone(IST) - timedelta(hours=9)).date()
    except (TypeError, ValueError):
        number = _NUMBER.search(link)         # notice numbers start with their date
        return datetime.strptime(number[1], "%Y%m%d").date() if number else None


def read(xml: bytes) -> tuple[int, list[Opening]]:
    """(how many notices the feed lists, the IPOs among them that open on the next working day)."""
    try:
        channel = fromstring(xml, forbid_dtd=True).find("channel")
    except (ParseError, DefusedXmlException, ValueError) as exc:
        raise FeedError(f"it did not send a feed ({type(exc).__name__})") from exc
    if channel is None:
        raise FeedError("it did not send a feed")
    items, found = channel.findall("item"), {}
    for item in items:
        match = _ANCHOR.match(item.findtext("title") or "")
        link = (item.findtext("link") or "").strip()
        day = _anchor_day(item, link) if match else None
        if day:
            company = " ".join(match["company"].split())
            found.setdefault((name_key(company), day),
                             Opening(company, day, link if link.startswith("https://") else None))
    return len(items), list(found.values())


def due(state: FeedState, now: datetime) -> bool:
    """Is it time to read the feed again?"""
    if state.tried_at is None:
        return True
    waited = now - state.tried_at
    if state.refusals >= 3:
        return waited >= timedelta(hours=REST_HOURS[min(state.refusals - 3, len(REST_HOURS) - 1)])
    last_look = datetime.combine(now.astimezone(IST).date(), LAST_LOOK, tzinfo=IST)
    return waited >= EVERY or state.tried_at < last_look <= now


def worked(now: datetime) -> FeedState:
    return FeedState(tried_at=now, ok_at=now)


def failed(state: FeedState, now: datetime, error: FeedFetchError | FeedError) -> FeedState:
    status = getattr(error, "http_status", None)
    return replace(state, tried_at=now, failures=state.failures + 1,
                   refusals=state.refusals + (status in REFUSED),
                   problem=f"HTTP {status}" if status in REFUSED else str(error)[:200])


def opening_alert(o: Opening) -> R.Alert:
    return R.Alert(
        f"ipo:{name_key(o.company)}:{o.anchors_on}", f"IPO opens {o.opens:%a} {R.day(o.opens)}: {o.company}",
        f"Its big investors were given shares on {R.day(o.anchors_on)}, one working day before bidding opens (later if "
        "that is a market holiday). An IPO stays open for at least 3 working days. Check the price and dates in your "
        "broker's app.", o.link)


def off_alert(state: FeedState, now: datetime) -> R.Alert | None:
    """After a day without the feed: otherwise silence would look like 'no IPOs'."""
    if state.failures < 3 or (state.ok_at and now - state.ok_at < timedelta(days=1)):
        return None
    since = f"since {R.day(state.ok_at.astimezone(IST).date())}" if state.ok_at else "yet"
    return R.Alert(f"ipo-feed:{state.ok_at or 'never'}", "IPO warnings are off",
                   f"BSE's feed could not be read {since}: {state.problem}. It will be tried again. "
                   "To test it: python3 -m catalystiq.alerts ipos")
