"""Discovery of NSE's official RSS feeds."""
from __future__ import annotations

import re
from urllib.parse import urlparse

from catalystiq import config
from .http_client import FeedFetcher, FeedFetchError

_XML_LINK_RE = re.compile(r"https?://[^\s\"'<>]+/content/RSS/[A-Za-z0-9_\-]+\.xml")


def feed_url(name: str) -> str:
    """Official URL for a feed name, e.g. 'Board_Meetings'."""
    return f"{config.RSS_BASE_URL}{name}.xml"


def feed_name(url: str) -> str:
    """'.../RSS/Board_Meetings.xml' -> 'Board_Meetings'."""
    return urlparse(url).path.rsplit("/", 1)[-1].removesuffix(".xml")


def extract_feed_urls(html: str) -> dict[str, str]:
    """Pull RSS URLs out of NSE's rss-feed page, keeping official hosts only.

    Returns {feed_name: url}. Links on any other host are ignored so a
    tampered or redirected page cannot add a foreign feed.
    """
    found: dict[str, str] = {}
    for url in _XML_LINK_RE.findall(html):
        if urlparse(url).hostname in config.OFFICIAL_HOSTS:
            found[feed_name(url)] = url
    return dict(sorted(found.items()))


def discover_feeds(fetcher: FeedFetcher) -> dict[str, str]:
    """Fetch NSE's RSS index page and return the advertised feeds.

    Raises FeedFetchError if the page cannot be fetched. It does NOT fall
    back to a hard-coded list: callers decide, so a failure is never
    silently presented as 'discovered'.
    """
    page = fetcher.get(config.RSS_INDEX_URL)
    return extract_feed_urls(page.content.decode("utf-8", errors="replace"))
