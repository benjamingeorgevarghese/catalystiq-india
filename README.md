# CatalystIQ India — NSE announcement collector (module 1)

Research and paper-trading platform. **This module only collects official NSE
corporate announcements.** It does not rank, score, recommend or trade.

## What the official feed actually provides (verified live)
Feeds live at `https://nsearchives.nseindia.com/content/RSS/<Name>.xml`; the
index of feeds is `https://www.nseindia.com/rss-feed`. Each `<item>` has only:
`title` (company name), `link` (sometimes empty), `description` (often ending
`|SUBJECT: <category>`), `pubDate` (`DD-Mon-YYYY HH:MM:SS`, IST, no zone).
**There is no ticker symbol**, so `symbol` is stored as NULL. Mapping names to
symbols needs an authorised master list (a later task), never a guess.

## Data flow
```
feeds.py (discover) -> http_client.py (retry) -> parser.py (XML->objects)
        -> collector.py (orchestrate) -> database/ (SQLite, dedup, fetch_log)
```

## Files
| File | Purpose |
|---|---|
| `config.py` | Constants: DB path, official URLs/host allow-list, default feeds, timeouts, retry count, staleness threshold. |
| `database/db.py` | `connect(path)` opens SQLite and creates schema; `init_schema(conn)` is idempotent. Tables: `announcements` (UNIQUE `dedup_key`), `fetch_log`. |
| `database/announcements_repo.py` | `AnnouncementRepository.insert_if_new` (INSERT OR IGNORE → True if new), `log_fetch`, `commit`, `count`. All SQL lives here. |
| `collectors/nse_announcements/models.py` | `Announcement` (frozen; `dedup_key` = sha256 of normalised company+raw timestamp+link+description, feed name excluded so cross-feed repeats collapse), `ParsedFeed`, `FeedResult`. |
| `…/parser.py` | `parse_feed` (XML→`ParsedFeed` via **defusedxml**, all DTD/entity/external constructs forbidden; rejects items with neither title nor description), `parse_timestamp` (every pubDate shape from the 23-feed audit → value + precision `second`/`minute`/`date` + format name; unknown shapes → None), `extract_category` (`SUBJECT:`), `extract_attributes` (lossless ordered `[key, value]` list from `|`-delimited text), `split_title` (separates `- Ex-Date: …` from Corporate_action titles). |
| `…/http_client.py` | `FeedFetcher.get`: timeout, exponential-backoff retries on connection errors/timeouts/truncated bodies/429/5xx; 4xx fails immediately. Streams raw wire bytes and decompresses itself so **two independent limits** apply while reading: compressed (2 MB) and decompressed (5 MB). `Content-Length` is only an early rejection. Oversize → `ResponseTooLarge`, never retried. |
| `…/feeds.py` | `feed_url`, `feed_name`, `extract_feed_urls` (official hosts only), `discover_feeds` (fetch index page; no silent fallback). |
| `…/collector.py` | `AnnouncementCollector.collect_feed/collect`: fetch→parse→store→log. Never raises on network/parse errors; marks feed `stale` if its `lastBuildDate` is >30 min old (data kept, flagged as delayed). |
| `…/__main__.py` | CLI entry point. |
| `tests/` | 75 offline unit tests (parser, timestamps, attributes, XML attacks, size limits, dedup/DB, retry, collector, staleness, discovery). No network needed. |

## Security model
- **XML attacks** (XXE, external DTDs, entity expansion): defusedxml forbids every DTD, so such documents are rejected before parsing.
- **Decompression bombs / oversized bodies**: separate compressed and decompressed limits in `http_client.py`.

## Timestamp precision
`published_at` is serialised at exactly the precision NSE gave: `…T10:47:09+05:30` (second), `…T18:34+05:30` (minute, no invented `:00`), `2026-11-20` (date). Missing → NULL. `published_at_raw` always keeps the original string.

## Never-invent guarantees
Missing link/category/symbol → NULL. Unparseable timestamp → `published_at`
NULL, original string kept in `published_at_raw`. The raw `<item>` XML is stored
for audit. `fetched_at` (when we saw it) is separate from `published_at`.

## Run
```bash
python3 -m venv .venv && . .venv/bin/activate && pip install -r requirements.txt
python -m pytest
python -m catalystiq.collectors.nse_announcements --discover
python -m catalystiq.collectors.nse_announcements            # default feeds
```
Schedule it every ~5 min (feed `ttl`) with cron/launchd. Note: the feed shows
only the latest items, so gaps occur if it is not polled often enough; this is
a feed limitation, and `fetch_log` records each poll so gaps are visible.

## Known limits
- RSS is a delayed/summary channel, not a tick-level live source; live prices
  will come from an authorised market-data API in a later module.
- Only feed contents are stored; announcement PDFs are not downloaded.
