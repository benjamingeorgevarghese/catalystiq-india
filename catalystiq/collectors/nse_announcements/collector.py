"""Orchestrates fetch -> parse -> store for one or more feeds."""
from __future__ import annotations

import logging
from datetime import datetime, timedelta, timezone

from catalystiq import config
from catalystiq.database.announcements_repo import AnnouncementRepository
from .feeds import feed_url
from .http_client import FeedFetcher, FeedFetchError
from .models import FeedResult
from .parser import FeedParseError, parse_feed

log = logging.getLogger(__name__)


class AnnouncementCollector:
    def __init__(self, fetcher: FeedFetcher, repo: AnnouncementRepository,
                 stale_after: timedelta = timedelta(minutes=config.STALE_AFTER_MINUTES),
                 now=lambda: datetime.now(timezone.utc)):
        self.fetcher, self.repo = fetcher, repo
        self.stale_after, self._now = stale_after, now

    def collect_feed(self, name: str, url: str | None = None) -> FeedResult:
        """Collect one feed. Never raises for network/parse problems.

        Failures are returned as status='error' and logged to fetch_log, so
        one bad feed cannot stop the others. Status 'stale' means the data
        was stored but the feed's own lastBuildDate is older than
        `stale_after`, i.e. NSE's feed is delayed - consumers should not
        treat it as live.
        """
        url = url or feed_url(name)
        now = self._now()
        result = FeedResult(feed_name=name, url=url, status="error")
        try:
            fetched = self.fetcher.get(url)
            result.http_status = fetched.http_status
            parsed = parse_feed(fetched.content, source_feed=name)
        except FeedFetchError as exc:
            result.error, result.http_status = str(exc), exc.http_status
        except FeedParseError as exc:
            result.error = f"parse error: {exc}"
        else:
            result.items_seen = len(parsed.items)
            result.items_rejected = len(parsed.rejected)
            result.feed_built_at = parsed.last_build_date
            result.items_new = sum(self.repo.insert_if_new(a, now) for a in parsed.items)
            built = parsed.last_build_date
            result.status = "stale" if built and now - built > self.stale_after else "ok"
            if parsed.rejected:
                log.warning("%s: rejected %d items: %s", name, len(parsed.rejected), parsed.rejected[:3])
        if result.status == "error":
            log.error("%s: %s", name, result.error)
        self.repo.log_fetch(result, now)
        self.repo.commit()
        return result

    def collect(self, feeds: dict[str, str] | list[str]) -> list[FeedResult]:
        """Collect several feeds; accepts names or a {name: url} mapping."""
        items = feeds.items() if isinstance(feeds, dict) else ((n, None) for n in feeds)
        return [self.collect_feed(n, u) for n, u in items]
