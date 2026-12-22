# CatalystIQ India

Research and paper-trading platform built on official NSE data. It does not recommend or trade.

| Part | What it does |
|---|---|
| Announcement collector | Collects NSE corporate announcements and keeps every raw form (most of this README) |
| Viewer | Local Streamlit app to read filings, corporate actions and IPOs |
| [Alerts](#alerts) | Tells you when an IPO is about to open, an ETF you own falls, or a company you own files something |
| [Importance classifier](#importance-classifier-research-stage) | Tests whether a local LLM can pick out the filings worth reading |
| IPO watcher | Records IPO facts and dates from NSE's IPO feeds, without ratings (`python -m catalystiq.ipo`) |

## Importance classifier (research stage)

Can a model running on the Mac find the filings worth reading? Each filing is rated High, Medium, Low or
Can't tell by two candidates: keyword rules (`rules-v1`) and a local LLM (`qwen3:4b` through Ollama, so no
filing leaves the machine). Ratings appear only on the viewer's evaluation pages.

**How it was tested**
- Model, prompt, answer checks and settings were frozen before any AI answer existed for a test filing.
- The 200 test filings were run once with that set-up.
- The reference is 91 hand labels made before seeing any AI answer, by one person.
- "Important" means labelled High or Medium: 22 of the 91.

| | Important filings missed | Unnecessary alerts | Exactly the same level |
|---|---:|---:|---:|
| Local LLM | 1 of 22 | 29 of 69 | 43 of 91 (47%) |
| Keyword rules | 7 of 22 | 25 of 69 | 39 of 91 (43%) |

**What it shows**
- As an alert filter the model caught 21 of 22 important filings against 15 for the rules, for 4 more
  unnecessary alerts. The one it missed had no accepted answer.
- On exact levels the two are not meaningfully different.
- The labels are noisy: of 59 filings labelled twice, the same level was chosen for 38 (Cohen's kappa 0.41).
- The set is small. A second candidate has to be judged on new, unseen filings.

Full record: [results](docs/importance/heldout_results_v1.md) and
[frozen set-up](docs/importance/candidate_v1.md). Labels and AI answers stay in `data/`, which is not in git,
so a fresh clone cannot reproduce these figures.

```bash
python -m catalystiq.importance ai check        # is Ollama running with the model?
python -m catalystiq.importance ai run --split practice --limit 5
python -m catalystiq.importance score           # keyword rules against the labels
python -m catalystiq.importance ai score        # add --run N if several set-ups have run
```

## What the official feed actually provides (verified live)
Feeds live at `https://nsearchives.nseindia.com/content/RSS/<Name>.xml`; the
index of feeds is `https://www.nseindia.com/rss-feed`. Each `<item>` has only:
`title` (company name), `link` (sometimes empty), `description` (often ending
`|SUBJECT: <category>`), `pubDate` (`DD-Mon-YYYY HH:MM:SS`, IST, no zone).
**There is no ticker symbol**, so `symbol` is stored as NULL. Mapping names to
symbols needs an authorised master list (a later task), never a guess.

**`Online_announcements` lists only the current day (IST) and starts over at midnight.** This is observed, not
documented by NSE. On every poll so far, the oldest item was from the same day: 07:31 on 23 Nov (polled 12:02),
00:03 on 12 Dec (polled 16:53) and 00:47 on 14 Dec (polled 10:40). Item counts also grow through the day
(177 → 213 → 268 on 23 Nov morning). So a run late in the evening sees almost the whole day, and anything filed
after the last run before midnight is gone for good.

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
| `database/announcements_repo.py` | `AnnouncementRepository.record_sighting` (identity lookup → new row or sighting; provenance + variants), `policy_for`, `begin_fetch`/`finish_fetch`, `commit`, `count`. All SQL lives here. |
| `collectors/nse_announcements/models.py` | `Announcement` (frozen; `dedup_key` = sha256 of normalised company+raw timestamp+link+description, feed name excluded so cross-feed repeats collapse), `ParsedFeed`, `FeedResult`. |
| `…/parser.py` | `parse_feed` (XML→`ParsedFeed` via **defusedxml**, all DTD/entity/external constructs forbidden; rejects items with neither title nor description), `parse_timestamp` (every pubDate shape from the 23-feed audit → value + precision `second`/`minute`/`date` + format name; unknown shapes → None), `extract_category` (`SUBJECT:`), `extract_attributes` (lossless ordered `[key, value]` list from `|`-delimited text), `split_title` (separates `- Ex-Date: …` from Corporate_action titles). |
| `…/http_client.py` | `FeedFetcher.get`: timeout, exponential-backoff retries on connection errors/timeouts/truncated bodies/429/5xx; 4xx fails immediately. Streams raw wire bytes and decompresses itself so **two independent limits** apply while reading: compressed (2 MB) and decompressed (5 MB). `Content-Length` is only an early rejection. Oversize → `ResponseTooLarge`, never retried. |
| `…/feeds.py` | `feed_url`, `feed_name`, `extract_feed_urls` (official hosts only), `discover_feeds` (fetch index page; no silent fallback). |
| `…/collector.py` | `AnnouncementCollector.collect_feed/collect`: fetch→parse→store→log. Never raises on network/parse errors; marks feed `stale` if its `lastBuildDate` is >30 min old (data kept, flagged as delayed). |
| `…/__main__.py` | CLI entry point. Exit codes: 0 ok, 1 a feed failed, 2 discovery failed, 3 database not ready, 4 skipped (database in use). |
| `…/runlock.py` | `run_lock(db)`: one collector run per database at a time (`<db>.lock`, taken before the database is opened). |
| `scheduler/` | Automatic collection with launchd: `python3 -m catalystiq.scheduler install/status/uninstall` (see Automatic collection). |
| `database/migrator.py`, `database/migrations/` | Versioned, backup-first, atomic migration runner; `0001` baseline, `0002` core v2, `0003` record identity + variants. |
| `…/identity.py` | Identity namespaces: `nse_item_v1` (algorithm 1, all feeds) and `corporate_action_content_v2` (algorithm 2, **Corporate_action only**), with the exact normalisation and eligibility rules. |
| `…/quality.py` | Pure detectors for quality flags (missing/unparseable/midnight/future-dated timestamps, filename 12h discrepancy, link/title gaps). |
| `viewer/` | Read-only Streamlit viewer: `python3 -m catalystiq.viewer`. Queries, design system, charts and four pages (see Viewer). |
| `tests/` | offline unit tests (parser, timestamps, attributes, XML attacks, size limits, dedup/DB, retry, collector, staleness, discovery). No network needed. |

## Security model
- **XML attacks** (XXE, external DTDs, entity expansion): defusedxml forbids every DTD, so such documents are rejected before parsing.
- **Decompression bombs / oversized bodies**: separate compressed and decompressed limits in `http_client.py`.

## Timestamp precision
`published_at` is serialised at exactly the precision NSE gave: `…T10:47:09+05:30` (second), `…T18:34+05:30` (minute, no invented `:00`), `2026-11-20` (date). Missing → NULL. `published_at_raw` always keeps the original string.

## Database (schema v2) - `data/catalystiq.db`
Three column groups on `announcements`, with ownership enforced by SQLite triggers:
1. **verbatim source** (immutable): `title_raw`, `description`, `link`, `published_at_raw`, `raw_item`, `source_feed`, `dedup_key`, `dedup_version`
2. **derived** (re-derivable from `raw_item`, versioned by `parser_version`): `company_name_clean`, `category`, `attributes_json` (ordered `[key, value]` pairs), `title_attributes_json`, `published_at` + `published_precision` + `published_format`, `feed_symbol`
3. **observation** (UTC): `first_seen_at` (immutable), `last_seen_at`, `first_seen_fetch_id` (immutable)

Other tables: `announcement_sources` (every feed that carried an announcement, with first/last seen and fetch ids),
`announcement_quality_flags` (assessments, never edits), `announcement_processing` (append-only attempts, owned by the
future intelligence module; `processed_at` lives only here), `fetch_log`, `schema_migrations`.
`dedup_key` follows versioned algorithm 1 (see `models.py`); derived fields never influence it. Rows cannot be deleted.

### Record identity (schema v3)
- `feed_policies`: per feed, which identity algorithm applies and what its pubDate means
  (`announcement_publication` / `feed_generation` / `unknown`, basis `documented` / `observed` / `assumed`).
  Only one policy exists: **Corporate_action → algorithm 2, `feed_generation`, basis `observed`** (our observed
  classification, not a statement from NSE). Every other feed has no policy and uses algorithm 1. The schema
  itself refuses algorithm 2 for any other feed.
- `announcement_identity_keys`: `(namespace, key) → announcement`, append-only. Every stored `dedup_key` is
  registered unchanged under `nse_item_v1`, plus the algorithm-1 key of every later raw form seen.
- `announcement_variants`: every distinct raw form of an announcement per feed (raw XML, its pubDate, first/last
  seen with fetch ids), so a feed rebuild that changes only the pubDate is recorded here instead of as a new row.
- Lookup order for each sighting: exact form (`nse_item_v1`) → for Corporate_action only, content key
  (`corporate_action_content_v2`: title, link and description with only whitespace runs collapsed; pubDate excluded)
  → otherwise a new announcement. Anything that is not an exact or content match becomes a separate record.
- The six Corporate_action rows stored twice before v3 (466-468, 470-472) are kept and carry a
  `historical_content_duplicate` flag naming their owner (182-187); the owners hold the algorithm-2 identity.

### Migrations (never automatic)
```bash
python -m catalystiq.database status
python -m catalystiq.database migrate --dry-run    # throw-away copy, prints all preservation checks
python -m catalystiq.database migrate              # verified read-only backup first, one atomic transaction
```
`catalystiq/database/migrator.py` takes a verified backup (integrity, row counts, content fingerprint, SHA-256 sidecar),
runs all pending migrations in one transaction, checks preservation against the backup before COMMIT and rolls back on any
failure. The collector refuses to start on an out-of-date schema. Rollback of a committed migration = restore the backup.

## Viewer (read-only)
```bash
python3 -m catalystiq.viewer                    # opens http://localhost:8501 in your browser (Ctrl+C stops it)
python3 -m catalystiq.collectors.nse_announcements   # fetch the latest filings, then press Refresh in the viewer
```
Options: `--port 8502`, `--db path/to/other.db`, `--no-browser`. Run from the project folder; the launcher starts
Streamlit from the project root so the theme in `.streamlit/config.toml` applies (usage statistics are turned off there).

The sidebar lists each page with a line on what it is for. The research and data pages:
- **Today**: what companies filed today (by NSE's time), upcoming board meetings and ex-dates, filings by hour and
  by subject. Click a filing to expand NSE's text, timing and source link. Before the first filing of the day, the
  charts show the last day that had filings and say so.
- **Filings**: search, date window, subject and feed filters (fund NAV notices hidden by default, always counted).
  Click a row to open the full record: NSE's text, NSE time vs. first seen, every form seen, fields, quality notes,
  original XML and identity keys.
- **Corporate actions**: one record per action ordered by ex-date, NSE's purpose verbatim, kind labels
  (Dividend, Split, Bonus, Buyback, Rights) matched from that text. Historical copies are kept but not listed.
- **Data status**: per-feed status, a 30-day collection calendar, gaps, and every collector run.

It also has **IPOs** (facts, dates and sources) and, under Evaluation, **Label filings** and
**Review AI suggestions** for the importance classifier.

The sidebar also shows when the collector last ran and how many feeds are current, with a Refresh button.
Look: a light workspace with a navy sidebar (`.streamlit/config.toml` and `viewer/ui.py` hold the same colours;
text meets WCAG AA contrast, chart colours pass colour-blind separation checks).

The main database is opened with SQLite `mode=ro`, so the viewer cannot change it. Labels and checks go to separate
files. The research pages show no AI ratings, scores or alerts. NSE text is
HTML-escaped and only `https://` links are clickable. Corporate_action timestamps (feed rebuild times) are never used
as publication times. Code: `viewer/queries.py` (data, tested without Streamlit), `viewer/ui.py` (design system),
`viewer/charts.py`, `viewer/views/*.py` (pages), `viewer/app.py` (sidebar navigation), `viewer/__main__.py` (launcher).

## Alerts

Tells you, once each, about:
- **IPOs about to open**: the evening before bidding starts;
- **falls in your ETFs**: at every further 10% below your buy price, and any fall of 3% or more from one official
  value to the next;
- **new filings** by the companies you own;
- **silence**: a fund with no new value for more than 6 days, an IPO feed that could not be read for a day, or a
  mistake in your list. Otherwise no news would look like good news.

**IPOs** come from BSE's official Notices feed. An IPO's big investors are given shares one working day before it opens,
and BSE announces that the same evening. From 15 to 21 Dec 2026 it announced 11, and all 11 opened on the next working
day.
- Not covered: IPOs without such investors, and small ones listed only on NSE.
- The feed starts over at midnight, so the Mac has to be awake in the evening.
- BSE's [terms](https://beta.bseindia.com/static/about/website_policy.html) bar automatic collection without consent,
  while its [RSS page](https://www.bseindia.com/rss-feed) invites people to let a feed reader fetch these feeds. So this
  behaves as a feed reader: one feed, about once an hour, for personal use, keeping only the IPO notices.

ETF values come from the "Declaration of NAV" notices the collector already stores, so no other source is needed. The
NAV is the fund's own value per unit for the day before; the market price can differ a little.

**It cannot warn about falls in shares.** NSE's filings carry no prices. Set price alerts for shares in your broker's
app; `check` names the ones that need it.

```bash
# 1. your list, never in git: data/holdings.csv
#      label,nse_name,kind,quantity,buy_price
#      GOLDBEES,NIPPON INDIA ETF GOLD BEES,fund,10,90.00
#      Infosys,Infosys Limited,share,,
python3 -m catalystiq.alerts check               # is every name found? what is and isn't watched?
python3 -m catalystiq.alerts ipos                # does BSE let this tool read its feed? which IPOs open next?
python3 -m catalystiq.alerts run --dry-run       # what would be sent now about your holdings
python3 -m catalystiq.alerts telegram            # optional: alerts on your phone, step by step
python3 -m catalystiq.alerts test
python3 -m catalystiq.alerts schedule install    # check every 15 minutes while the Mac is awake
```

- Alerts appear as a notification on the Mac, and in Telegram if you set up your own bot. Its token and your chat id go
  in `.env` (`CATALYSTIQ_TELEGRAM_TOKEN`, `CATALYSTIQ_TELEGRAM_CHAT_ID`), which is not in git.
- The main database is opened read-only. What was sent is remembered in `data/alerts.db`; a message that fails is tried
  again on the next check.
- Facts only: it never says buy, sell or hold. The limits (10%, 3%, 6 days) are constants in `alerts/rules.py`.

## Git hygiene
`.gitignore` excludes `data/*` (databases, backups, WAL files), `.env*`, keys and caches; `tests/test_repo_hygiene.py` enforces it.
See `docs/timestamp_anomalies.md` for the evidence behind the quality flags.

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
GitHub runs the tests on Linux for every pull request. To run them on macOS as well, open Actions, choose
**Tests** and press **Run workflow**.

The feed shows only today's items (see above), so filings are lost if no run happens between their
publication and midnight. `fetch_log` records each poll, so gaps are visible.

## Automatic collection (macOS)
```bash
python3 -m catalystiq.scheduler install      # collect every 5 minutes, starting now
python3 -m catalystiq.scheduler status       # is it on, and when did it last collect?
python3 -m catalystiq.scheduler uninstall    # stop collecting automatically (data and logs are kept)
```
`install` registers a launchd job (`~/Library/LaunchAgents/local.catalystiq.collector.plist`) that runs the
collector with the Python you installed it with, every 5 minutes (the feeds' advertised `ttl`; faster is refused).
It starts again by itself after a restart. It refuses a database that is missing or needs a migration.
- **Only while the Mac is awake.** The first run after waking collects whatever is still in the feeds, but the
  announcements feed starts over at midnight IST. Anything filed after the Mac sleeps in the evening is lost
  unless a run happens before midnight. Evenings are busy, because many companies publish results after market
  close. An always-on host (the planned cloud deployment) removes this limit.
- **Output:** `~/Library/Logs/CatalystIQ/collector.log` (moved to `collector.log.1` at 5 MB). Every poll is also in `fetch_log`.
- **One run at a time:** each run holds `data/catalystiq.db.lock`. A run that finds it taken exits with code 4 and
  touches nothing. The test suite holds the same lock, so scheduled runs pause while tests run.
- **Safety timer:** a run that takes over 10 minutes is stopped (exit code 5). Normal runs take seconds.
- macOS may show a "Background Items Added" notice for `python3`: that is this job.

## Known limits
- RSS is a delayed/summary channel, not a tick-level live source; live prices
  will come from an authorised market-data API in a later module.
- Only feed contents are stored; announcement PDFs are not downloaded.
- **NSE's IPO feeds do not say when an IPO opens.** From 15 to 22 Dec 2026 they carried first drafts, then nothing
  until the final prospectus, an advertisement and the listing circular, which come once bidding is over. None of the
  nine IPOs open on 22 Dec had appeared. The watcher records past issues; the reminder comes from [Alerts](#alerts).
