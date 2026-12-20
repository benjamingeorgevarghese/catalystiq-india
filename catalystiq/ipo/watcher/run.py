"""One watcher run: fetch each IPO feed, store evidence, classify new items, extend the timeline.

Per feed, the same pattern as the announcement collector:
  * a 'running' fetch row is committed before anything is fetched;
  * one bad feed never stops the other;
  * a storage failure rolls back that feed's changes, is recorded on its fetch row as
    error_kind='storage', and is then re-raised.

Gap detection compares this fetch's items with the previous successful fetch of the same
feed. Only well-formed items count: NSE's blank item sits at the top of every
Offer_Documents fetch, so counting it would hide a real gap.
  * rolling list (Offer_Documents): no shared item means more new items arrived than the
    list holds, so some may have been missed.
  * daily list (Circulars): no shared item is only suspicious within the same IST day. A
    new day starts a new list. Losing late-evening items is prevented by scheduling a run
    just before midnight, not by this check.

A feed that NSE has refused three times in a row is paused for a while (see cooldown.py).
No request is sent and nothing is stored while it is paused.
"""
from __future__ import annotations

import time
from datetime import datetime, timedelta, timezone
from typing import Callable

from catalystiq.collectors.nse_announcements.http_client import FeedFetcher, FeedFetchError, ResponseTooLarge
from catalystiq.ipo import config

from .classify import IPO_RELEVANCE, Flag, classify
from .cooldown import cooldown
from .feed import IpoFeedParseError, ParsedIpoFeed, parse_ipo_feed, pub_date_of
from .store import FeedRunResult, IpoRepository, from_utc_iso
from .timeline import apply_classification


class UnauthorisedSource(Exception):
    """A URL outside the approved IPO feed list was requested; nothing was fetched."""


class IpoWatcher:
    def __init__(self, fetcher: FeedFetcher, repo: IpoRepository, *,
                 now: Callable[[], datetime] = lambda: datetime.now(timezone.utc),
                 clock: Callable[[], float] = time.perf_counter,
                 stale_after: timedelta = timedelta(minutes=config.STALE_AFTER_MINUTES)):
        self.fetcher, self.repo = fetcher, repo
        self._now, self._clock, self.stale_after = now, clock, stale_after

    def run(self, feeds: dict[str, str] | None = None) -> list[FeedRunResult]:
        """Watch every feed once. The caller must hold the IPO run lock."""
        feeds = dict(config.IPO_FEEDS if feeds is None else feeds)
        for name, url in feeds.items():
            if url not in config.ALLOWED_FETCH_URLS or config.IPO_FEEDS.get(name) != url:
                raise UnauthorisedSource(f"{name}: {url} is not an approved IPO feed")
        self.repo.close_abandoned_fetches(self._now())
        self.repo.commit()
        results = []
        for name, url in feeds.items():
            pause = cooldown(self.repo.recent_fetches(name), self._now())
            if pause is None:
                results.append(self.watch_feed(name, url))
                continue
            until = pause.until.astimezone(config.EXCHANGE_TZ)
            results.append(FeedRunResult(feed=name, url=url, status="paused", paused_until=pause.until,
                                         error=f"NSE refused it {pause.refusals} times in a row (HTTP 403/429); "
                                               f"no request sent until {until:%d-%b %H:%M} IST"))
        return results

    def watch_feed(self, feed: str, url: str) -> FeedRunResult:
        now = self._now()
        result = FeedRunResult(feed=feed, url=url)
        fetch_id = self.repo.begin_fetch(feed, url, now)
        self.repo.commit()
        t0 = self._clock()
        parsed = None
        try:
            fetched = self.fetcher.get(url)
            result.http_status = fetched.http_status
            result.bytes_compressed = fetched.compressed_bytes
            result.bytes_decoded = len(fetched.content)
            parsed = parse_ipo_feed(fetched.content, feed)
        except FeedFetchError as exc:
            result.error, result.http_status = str(exc), exc.http_status
            result.error_kind = ("size_limit" if isinstance(exc, ResponseTooLarge)
                                 else "http" if exc.http_status else "network")
        except IpoFeedParseError as exc:
            result.error = f"parse error: {exc}"
            result.error_kind = "forbidden_xml" if str(exc).startswith("forbidden") else "parse"

        storage_error: Exception | None = None
        if parsed is not None:
            try:
                self._store(fetch_id, parsed, result, now)
            except Exception as exc:          # undo this feed's changes, record, re-raise
                self.repo.rollback()
                storage_error = exc
                result.status, result.error_kind = "error", "storage"
                result.error = f"storage error: {type(exc).__name__}: {exc}"
                result.items_new = result.ipo_items_new = result.events_new = result.items_malformed = 0
                result.overlap_with_previous = result.gap_suspected = None
        result.duration_ms = int((self._clock() - t0) * 1000)
        self.repo.finish_fetch(fetch_id, result, self._now())
        self.repo.commit()
        if storage_error is not None:
            raise storage_error
        return result

    # ------------------------------------------------------------------ internals
    def _store(self, fetch_id: int, parsed: ParsedIpoFeed, r: FeedRunResult, now: datetime) -> None:
        r.feed_built_at, r.feed_built_at_raw = parsed.last_build_date, parsed.last_build_date_raw
        r.items_seen = len(parsed.items)
        previous = self.repo.previous_successful_fetch(parsed.feed, fetch_id)

        new = []
        for item in parsed.items:
            item_id, is_new = self.repo.record_item(parsed.feed, item, fetch_id, now)
            if is_new:
                new.append((item_id, item, classify(parsed.feed, item)))

        # Oldest first, so each company's timeline is built in the order things happened.
        today = now.astimezone(config.EXCHANGE_TZ).date()
        new.sort(key=lambda t: (t[2].pub_date or today, -t[1].position))
        for item_id, item, c in new:
            classification_id = self.repo.add_classification(item_id, c, now)
            for flag in c.flags:
                self.repo.add_flag(flag, now, item_id=item_id)
            r.ipo_items_new += c.relevance in IPO_RELEVANCE
            r.events_new += apply_classification(self.repo, item, item_id, classification_id, c, now)
        r.items_new = len(new)
        r.items_malformed = self.repo.relevance_counts_in_fetch(fetch_id).get("malformed", 0)

        dates = [d for d in (pub_date_of(i.pub_date_raw) for i in parsed.items) if d]
        r.oldest_item_date, r.newest_item_date = (min(dates), max(dates)) if dates else (None, None)

        if previous is not None:
            previous_ids = self.repo.well_formed_item_ids_in_fetch(previous["id"])
            current_ids = self.repo.well_formed_item_ids_in_fetch(fetch_id)
            r.overlap_with_previous = len(previous_ids & current_ids)
            r.gap_suspected = self._gap_suspected(parsed.feed, previous, previous_ids, current_ids, now)
            if r.gap_suspected:
                self.repo.add_flag(Flag("feed_gap_suspected", "warning",
                                        {"feed": parsed.feed, "previous_fetch_id": previous["id"],
                                         "previous_items": len(previous_ids), "current_items": len(current_ids),
                                         "window": config.FEED_WINDOWS.get(parsed.feed)}),
                                   now, fetch_id=fetch_id)
        built = parsed.last_build_date
        r.status = "stale" if built and now - built > self.stale_after else "ok"

    @staticmethod
    def _gap_suspected(feed: str, previous, previous_ids: set[int], current_ids: set[int], now: datetime) -> bool:
        if not previous_ids or not current_ids or previous_ids & current_ids:
            return False
        window = config.FEED_WINDOWS.get(feed)
        if window == "rolling":
            return True
        if window == "daily":
            previous_day = from_utc_iso(previous["started_at"]).astimezone(config.EXCHANGE_TZ).date()
            return previous_day == now.astimezone(config.EXCHANGE_TZ).date()
        return False
