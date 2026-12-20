"""Orchestrates fetch -> parse -> store for one or more feeds."""
from __future__ import annotations

import logging
import time
from datetime import datetime, timedelta, timezone

from catalystiq import config
from catalystiq.database.announcements_repo import AnnouncementRepository
from .feeds import feed_url
from .http_client import FeedFetcher, FeedFetchError, ResponseTooLarge
from .models import FeedResult
from .parser import PARSER_VERSION, FeedParseError, parse_feed
from .quality import DETECTOR_VERSION, detect_flags

log = logging.getLogger(__name__)


class AnnouncementCollector:
    def __init__(self, fetcher: FeedFetcher, repo: AnnouncementRepository,
                 stale_after: timedelta = timedelta(minutes=config.STALE_AFTER_MINUTES),
                 now=lambda: datetime.now(timezone.utc), clock=time.perf_counter):
        self.fetcher, self.repo = fetcher, repo
        self.stale_after, self._now, self._clock = stale_after, now, clock

    def collect_feed(self, name: str, url: str | None = None) -> FeedResult:
        """Collect one feed. Never raises for network/parse errors.

        Failures are returned as status='error' and logged to fetch_log, so
        one bad feed cannot stop the others. Status 'stale' means the data
        was stored but the feed's own lastBuildDate is older than
        `stale_after`, i.e. NSE's feed is delayed - consumers should not
        treat it as live.

        Provenance: a fetch_log row is written (status 'running') and committed
        BEFORE any announcement is stored, and every announcement sighting -
        new or duplicate - is linked to it. A storage failure is different from
        a feed failure: it is recorded as error_kind='storage' and re-raised.
        """
        url = url or feed_url(name)
        now = self._now()
        result = FeedResult(feed_name=name, url=url, status="error")
        fetch_id = self.repo.begin_fetch(name, url, now)
        self.repo.commit()
        t0 = self._clock()
        parsed = None
        try:
            fetched = self.fetcher.get(url)
            result.http_status = fetched.http_status
            result.bytes_compressed = fetched.compressed_bytes
            result.bytes_decoded = len(fetched.content)
            parsed = parse_feed(fetched.content, source_feed=name)
        except FeedFetchError as exc:
            result.error, result.http_status = str(exc), exc.http_status
            result.error_kind = ("size_limit" if isinstance(exc, ResponseTooLarge)
                                 else "http" if exc.http_status else "network")
        except FeedParseError as exc:
            result.error = f"parse error: {exc}"
            result.error_kind = "forbidden_xml" if str(exc).startswith("forbidden") else "parse"

        storage_error: Exception | None = None
        if parsed is not None:
            try:
                result.items_seen = len(parsed.items)
                result.items_rejected = len(parsed.rejected)
                result.feed_built_at = parsed.last_build_date
                stamps = [a.published_at for a in parsed.items if isinstance(a.published_at, datetime)]
                result.oldest_item_at = min(stamps) if stamps else None
                result.newest_item_at = max(stamps) if stamps else None
                result.items_without_timestamp = sum(a.published_at is None for a in parsed.items)
                new = new_variants = 0
                for a in parsed.items:
                    s = self.repo.record_sighting(a, fetch_id=fetch_id, seen_at=now,
                                                  flags=detect_flags(a, now),
                                                  parser_version=PARSER_VERSION,
                                                  detector_version=DETECTOR_VERSION)
                    new += s.is_new
                    new_variants += s.new_variant
                result.items_new = new
                result.items_new_variants = new_variants
                built = parsed.last_build_date
                result.status = "stale" if built and now - built > self.stale_after else "ok"
                if parsed.rejected:
                    log.warning("%s: rejected %d items: %s", name, len(parsed.rejected), parsed.rejected[:3])
            except Exception as exc:       # storage problem: undo this feed's items, record, re-raise
                self.repo.rollback()
                storage_error = exc
                result.status, result.error_kind = "error", "storage"
                result.error = f"storage error: {type(exc).__name__}: {exc}"
                result.items_new = 0
                result.items_new_variants = 0
        result.duration_ms = int((self._clock() - t0) * 1000)
        if result.status == "error":
            log.error("%s: %s", name, result.error)
        self.repo.finish_fetch(fetch_id, result, PARSER_VERSION)
        self.repo.commit()
        if storage_error is not None:
            raise storage_error
        return result

    def collect(self, feeds: dict[str, str] | list[str]) -> list[FeedResult]:
        """Collect several feeds; accepts names or a {name: url} mapping."""
        items = feeds.items() if isinstance(feeds, dict) else ((n, None) for n in feeds)
        return [self.collect_feed(n, u) for n, u in items]
