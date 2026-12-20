# IPO module, phase I1: the IPO watcher and its database

- **Status:**
  - Proposed 2026-12-15. The owner approved it with D1(a) and D2(a).
  - Phase I1a was built on 2026-12-16 and has had its one supervised live run.
  - §11 records what changed from the proposal while building it.
  - Phase I1b (automatic collection) was approved and built on 2026-12-16. The owner
    switched it on at 01:02 IST on 2026-12-18. See `docs/ipo/i1b_plan.md`.
  - Phase I2 (documents and issue details, without Telegram) was approved and built on
    2026-12-18. See `docs/ipo/i2_plan.md` §6.
  - Nothing is committed.
- **Next gate:** the owner's choice of the next IPO step (see `docs/ipo/i2_plan.md` §6).

## 1. What I1 delivers, and what it doesn't

**Delivers:**
- **An isolated IPO database,** `data/ipo.db`, with its own migrations, lock and
  backups.
- **A watcher** that reads two official NSE RSS feeds and records three things:
  - every IPO document filing: draft offer document, red herring prospectus (RHP),
    prospectus, and advertisements;
  - every IPO listing circular, including the SME and "trade for trade" ones;
  - a per-company timeline of these events.
- **Subscription snapshots** that the owner captures by hand. They are point-in-time
  and append-only.
- **A command line:** `python3 -m catalystiq.ipo migrate | watch | status | events | snapshot`.
- **Tests:** isolation guards plus unit tests built on copies of real feed data.

**Doesn't deliver** (later phases, §9):
- downloading or reading documents;
- price band, dates or issue size from documents;
- alerts;
- Claude analysis;
- scores;
- the scorecard;
- scheduling. I1 runs on demand; scheduling is I1b, after the owner reviews the
  output.

## 2. Data sources and authorisation

**What NSE's terms say** (read 2026-12-15 at nseindia.com/nse-terms-of-use):
- They prohibit "systematic or automated data collection" (scraping, data mining,
  extraction, harvesting) from NSE's website and app.
- They restrict copying or storing content without NSE's written permission. Content
  that is "available for download" is treated differently.
- They forbid using NSE's data for virtual trading or simulation.

**What NSE's RSS page says** (nseindia.com/static/rss-feed): it invites users to
subscribe through feed readers, which retrieve updates automatically.

The existing announcement collector, and this watcher, rely on that RSS invitation.
This is a reading of the terms, not legal advice. Written permission from NSE (D4)
would settle it.

| Source | Used in I1? | Basis |
|---|---|---|
| RSS `Offer_Documents.xml` | **Yes** | Official RSS feed, which NSE invites feed readers to poll. Lists DRHP, PROSP and ADV filings "for its IPO", plus non-IPO items (commercial paper, trust deeds) that are stored and marked not-IPO. |
| RSS `Circulars.xml` | **Yes** | Official RSS feed. Carries the "Listing of Equity Shares of X (IPO)" and "(SME IPO)" circulars, and "Trade for Trade" circulars. |
| Documents the feed items link to (PDF/ZIP on nsearchives) | **No; decision D1** | NSE treats downloadable content differently, but automatically downloading every linked document is closer to "systematic collection". |
| NSE IPO web page and `/api/ipo-current-issue` | **Never** | An undocumented website endpoint. The terms forbid automated collection. |
| Live subscription figures | **Owner capture only; decision D2** | No permitted automated source was found. Final figures by category may come from official documents once D1 allows it. |
| Anchor allocation list | Later (I3) | From an official document. Which permitted document carries the full list is still to be confirmed. |
| Prices for the scorecard (bhavcopy, index) | Later (I5); decision D3 | Same terms question. The virtual-trading/simulation clause also matters here: the scorecard measures real outcomes and runs no virtual portfolio. |
| RSS `Statement_Of_Deviation.xml` | Later (I6) | Official RSS feed. After listing, it shows whether IPO money was used as promised. |
| Grey market premium (GMP) | **Never** | Unofficial and unregulated. |

**What the feeds looked like on 2026-12-15 (23:30 IST):**
- **Offer_Documents:**
  - 17 items, dated 30-Sep-2026 to 15-Dec-2026, so it looks like a rolling list rather
    than a daily one;
  - `pubDate` is a date only (`15-Dec-2026`);
  - PROSP and ADV links contain the ISIN, for example `FP_INE1EEP01028_15DEC2026.pdf`; DRHP
    links (`AD_IPO_8112_….zip`) do not;
  - the first item was blank: `<title/><link/><pubDate/>` and the description
    " has filled  for its IPO ". It must be stored, flagged as malformed, and ignored.
- **Circulars:**
  - 32 items, all dated 15-Dec-2026 with a 00:00:00 time, so it looks like a
    today-only list. If so, it needs the same before-midnight run as the
    announcements feed;
  - 4 IPO listing circulars, including one SME, and 1 trade-for-trade circular.

## 3. Isolation

| Part | Existing CatalystIQ | IPO module |
|---|---|---|
| Package | `catalystiq.collectors`, `catalystiq.database`, `catalystiq.scheduler`, `catalystiq.viewer` | `catalystiq.ipo` (new) |
| Database | `data/catalystiq.db` (schema v3) | `data/ipo.db`: a separate file, with no tables in the main database |
| Migrations | m0001–m0003. **m0004 is Phase B2 and stays gated.** | Its own chain, `i0001…`, in `catalystiq/ipo/db/migrations/` |
| Run lock | `data/catalystiq.db.lock` | `data/ipo.db.lock`, so the two never block each other |
| Backups | `data/backups/` | `data/backups/ipo/` |
| Scheduler | launchd `local.catalystiq.collector` | Later (I1b): its own launchd job and log |
| Feeds | The 4 announcement feeds | `Offer_Documents`, `Circulars` |

**Rules, which tests enforce:**
- **No edits to any existing module.** The IPO package may import only this allowlist
  of existing code, read-only:
  - `FeedFetcher` (HTTP with size limits and retries);
  - `run_lock`;
  - `parse_timestamp`;
  - the migrator's verified-backup and single-transaction helpers, and the
    `Migration` dataclass;
  - `catalystiq.config`'s HTTP constants.
- **One-way imports.** Existing packages never import `catalystiq.ipo`, and no test
  outside `tests/ipo/` imports it.
- **The IPO code never touches the main database:**
  - it never refers to `data/catalystiq.db`;
  - it opens only `data/ipo.db`;
  - its feed list must not overlap the collector's.
- **Allowed network addresses.** The IPO code may contact only
  `https://nsearchives.nseindia.com/content/RSS/{Offer_Documents,Circulars}.xml`.
  - A test fails if any `nseindia.com/api` address appears.
  - Document addresses are added only under D1.
- **Existing tests stay untouched.** IPO tests live in `tests/ipo/`, with their own
  guard that the real `data/ipo.db` is never modified.

## 4. Database schema, migration i0001

All timestamps are UTC ISO-8601 with microseconds, as in the main database.

**Two kinds of table:**
- **Source evidence** cannot be changed or deleted; triggers enforce this.
- **Derived data** is versioned and append-only. A new classifier version adds rows;
  it never rewrites old ones.

| Table | Kind | Purpose and key columns |
|---|---|---|
| `ipo_fetch_log` | Append-only. A finished row is frozen. | One row per feed fetch: `feed`, `url`, `started_at`, `finished_at`, `status` (running/ok/stale/error), `http_status`, bytes, `feed_built_at` (+raw), `items_seen/new/malformed`, oldest and newest item date, `overlap_with_previous`, `gap_suspected`, `error_kind`, `error`, `watcher_version` |
| `ipo_feed_items` | Immutable evidence | Each distinct item exactly as received: `feed`, `item_key` (SHA-256 of the normalised item), `raw_item` (its XML), `title_raw`, `link`, `description_raw`, `pub_date_raw`, `first_seen_at`, `first_seen_fetch_id`. UNIQUE(`feed`, `item_key`). |
| `ipo_item_sightings` | Append-only | (`item_id`, `fetch_id`): every fetch an item appeared in. This measures how long each feed keeps an item (its window) and detects gaps. |
| `ipo_item_classifications` | Derived, append-only | `item_id`, `classifier_version`, `classified_at`, `relevance` (ipo_document / ipo_circular / not_ipo / malformed), `doc_type_raw` (e.g. `DP_DRHP`), `doc_type` (draft_offer_document / red_herring_prospectus / prospectus / advertisement / other_ipo_document), `circular_kind` (listing / trade_for_trade), `board` (mainboard / sme / unknown), `company_name`, `name_key`, `isin` (check digit verified), `pub_date`, `reasons_json`. UNIQUE(`item_id`, `classifier_version`). |
| `ipo_issuers` | Mostly immutable | `name_key` (unique), `display_name`, `isin` (unique; may go from empty to a value, never from one value to another), `first_seen_at`, `first_seen_item_id` |
| `ipo_issues` | Immutable | One IPO attempt: `issuer_id`, `board`, `first_evidence_item_id`, `created_at`. RHP, PROSP, ADV and listing evidence attach to the issuer's open issue; DRHPs attach to the issuer only (the pipeline). A new issue starts after a listing, or after 12 months without one. |
| `ipo_events` | Immutable | The timeline: `issuer_id`, `issue_id` (empty for a DRHP), `event_type` (draft_filed / rhp_filed / advertisement_filed / prospectus_filed / listing_circular / trade_for_trade_circular / other_document_filed), `event_date` (the source's date), `source_item_id`, `classification_id`, `detected_at`. UNIQUE(`source_item_id`, `event_type`). |
| `ipo_documents` | Immutable registry | Each linked document: `url` (unique), `doc_type`, `issuer_id`, `issue_id`, `source_item_id`, `registered_at`. Downloads would be recorded in a separate append-only table, added with D1 (I2). |
| `ipo_subscription_snapshots` | Immutable | `issue_id`, `source_kind` (owner_capture / official_document / licensed_feed / permitted_api), `source_ref`, `as_of` (the time the source states), `captured_at`, `is_final`, `supersedes_snapshot_id`, `notes`. A correction is a new snapshot, never an edit. |
| `ipo_subscription_rows` | Immutable | (`snapshot_id`, `category`) with category QIB / QIB_EX_ANCHOR / NII / NII_BIG / NII_SMALL / RETAIL / EMPLOYEE / SHAREHOLDER / POLICYHOLDER / ANCHOR / TOTAL, plus `shares_offered`, `shares_bid`, `times_subscribed` and `applications`. The import rejects a row whose times-subscribed figure doesn't match bid ÷ offered (within rounding). |
| `ipo_quality_flags` | Append-only | Malformed items, unknown document codes, ISIN conflicts, names that don't match, suspected feed gaps |
| `schema_migrations` | Same as the main database | The IPO chain's own history and checksums |

**Point-in-time rule.** Every query that feeds a decision takes a `cutoff` and sees
only rows with `captured_at <= cutoff`. A test proves that a snapshot added after the
cutoff changes nothing.

**Later phases add tables through new IPO migrations:**
- `ipo_document_retrievals` and `ipo_document_pages` (page text plus its hash);
- `ipo_facts` (value, unit, period, document SHA-256, PDF page, printed page label,
  quote, verification);
- `ipo_anchor_allocations`;
- `ipo_peer_comparisons`;
- `ipo_ai_analyses` (model, prompt version, cost);
- `ipo_scores` (the rules file's SHA-256, inputs, outputs);
- `ipo_decision_snapshots`;
- `ipo_outcomes` (price, source file SHA-256, captured_at);
- an alerts outbox.

## 5. How a watcher run works

1. Take the IPO run lock. If another run holds it, exit with code 4 and change
   nothing.
2. Open `data/ipo.db`. If it is missing or not at the IPO schema version, refuse with
   exit code 3. A run never migrates the database.
3. For each feed, one transaction per feed, so one bad feed can't stop the other:
   1. Write a `running` row to the fetch log and commit it.
   2. Fetch the feed with the existing `FeedFetcher` (same size limits and retries).
   3. Parse it with defusedxml. DTDs, entities and external references are refused,
      as in the main parser.
   4. Store new items, and record a sighting for every item.
   5. Classify new items. This is pure code with a version number; it never guesses.
      An unknown document code is stored as "other" and flagged.
   6. Create or link issuers, issues, events and documents for the relevant items.
      - A company is matched by exact normalised name, or by ISIN when the link
        carries one.
      - There is no fuzzy matching. A near-miss gets a flag instead.
   7. Compare with the previous successful fetch. If no items overlap, raise
      `gap_suspected`.
   8. Finish the fetch row and commit.
4. Exit codes match the collector: 0 ok, 1 a feed failed, 3 database not ready, 4 busy.

**Classifier v1 patterns** (from the real feeds):
- **Offer_Documents:**
  - the description must match `^<company> has filled <CODE> for its IPO$`. "filled"
    is NSE's own wording;
  - company = the title;
  - ISIN = the `IN…` code in the link's filename, which must pass its check digit;
  - non-matching items with content are `not_ipo`; empty items are `malformed`.
- **Circulars:**
  - `Listing of Equity Shares of <company> (IPO|SME IPO)` → a listing;
  - `Trade for Trade - <company> (IPO|SME IPO)` → trade for trade;
  - every other circular is stored as `not_ipo`, so a later classifier version can
    re-read it.

## 6. Owner-captured subscription snapshots (D2, recommended)

The owner reads the figures on NSE's IPO page and records them:

```bash
python3 -m catalystiq.ipo snapshot add --issue 12 --as-of "2026-12-15 17:00" --source "NSE IPO page" --row QIB:1.2e7:9.1e8 --row RETAIL:…
```

- **Validation:** every row is checked before anything is stored.
- **One per capture:** each capture becomes one immutable snapshot.
- **Two times:** `as_of` is the time NSE's page states, and `captured_at` is when the
  owner entered it.
- **Corrections:** a correction is a new snapshot that points to the one it replaces.

## 7. Command line (I1)

```text
python3 -m catalystiq.ipo migrate [--create] [--dry-run]   # IPO database only; verified backup first
python3 -m catalystiq.ipo watch                            # one run over both feeds
python3 -m catalystiq.ipo status                           # last fetches, feed windows, flags
python3 -m catalystiq.ipo events [--days 30]               # IPO timeline
python3 -m catalystiq.ipo snapshot add|list ...            # owner-captured subscription data
```

## 8. Tests

### 8.1 Already in place: guards for existing behaviour

These are in `tests/test_isolation_guards.py`, 20 tests. They passed against the
existing code, and the full suite went from 317 to 337 passing.
- **Main schema:** the v3 schema (9 tables, 6 indexes, 12 triggers) is pinned to
  `tests/fixtures/main_schema_v3.sql`. The main database may not contain any `ipo*`
  object.
- **Main migration chain:** pinned at m0001–m0003. Adding any main migration fails
  until Phase B2 is approved.
- **Released migration files:** their SHA-256 hashes are pinned. These equal the
  checksums recorded in the canonical database.
- **Collector settings:** its default feeds and database path are pinned. The IPO
  feeds may not be added to it.
- **Scheduler:** the collector's launchd label is pinned.
- **Import direction:** existing packages may never import `catalystiq.ipo`. The
  scanner that checks this is itself tested, so the guard can't pass vacuously.
- **Git ignore rules:** the future paths `data/ipo.db`, its sidecars and lock,
  `data/backups/ipo/` and `data/ipo_documents/` must be git-ignored.

I checked by hand that the schema guard fails when a table is added or a trigger is
dropped.

### 8.2 With I1, in `tests/ipo/`

No test uses the network. Fixtures are byte-for-byte copies of the real feeds from
2026-12-15, with a SHA-256 manifest, as in `tests/fixtures/corporate_action/`. The
tests cover:
- **Migration:** i0001 on a fresh database, the verified backup, the dry run, and
  refusal of a database that is newer than the code or unmanaged.
- **Triggers:** source evidence can't be updated or deleted, a finished fetch is
  frozen, an ISIN can go from empty to a value but never change, snapshots are
  immutable.
- **Parser:** both fixtures, the blank item, date-only `pubDate`, and hostile XML
  (reusing the main project's XXE and billion-laughs cases).
- **Classifier:**
  - every document code seen;
  - an unknown code, which must be flagged;
  - non-IPO items;
  - SME versus mainboard;
  - listing and trade-for-trade circulars;
  - ISIN check digits, valid and invalid.
- **Identity:** circulars link to document filings by exact name or ISIN; near-misses
  are flagged and never merged.
- **Watcher run:** a run with a fake fetcher, a failing feed alongside a working one,
  the busy lock (exit 4), a missing database (exit 3), and gap detection.
- **Point-in-time:** a decision query at a cutoff ignores later snapshots.
- **Snapshot import:** validation, the times-subscribed consistency check, and
  correction chains.
- **Isolation:** the allowlist of imports and network addresses, no reference to
  `data/catalystiq.db`, and a full watcher run that leaves a copy of a main database
  byte-identical.
- **IPO database guard:** a session guard in `tests/ipo/conftest.py` fails if the
  real `data/ipo.db` changes during tests.
- **Regression:** the whole existing suite must still pass, with the IPO tests on
  top.

## 9. Roll-out and approval gates

| Phase | What | Gate |
|---|---|---|
| **I1a** | IPO database, watcher for both feeds, classifier, events, owner-captured snapshots, command line, tests | Approval of this design. Afterwards, one supervised live run creates `data/ipo.db` and I show you the output. |
| **I1b** | Schedule the watcher: its own launchd job, every 15 minutes, plus one run just before midnight IST for the today-only Circulars feed | Owner's OK after reviewing I1a's output |
| I2 | Retrieve documents (per D1). Read issue details (price band, dates, lot size, issue size, fresh/OFS) from the documents, with page references. Telegram alerts for open, close and listing. | D1, plus a Telegram bot the owner creates |
| I3 | Facts for the five pillars, including the anchor book, from a single Claude call (the baseline), with page verification | Approval; PDF text dependency |
| I4 | Rules file and engine; consider/skip with explanations | Owner's thresholds |
| I5 | Decision snapshots and the listing-day / 30-day scorecard | D3 |
| I6 | Research agent compared with the baseline; deviation monitoring after listing | Approval |

**These never change without the owner's explicit approval:**
- no commits and no pushes;
- the B2 / m0004 approval gate;
- the existing announcement collector, scheduler, viewer and main database.

## 10. Decisions for the owner

**Decided:**
- **D1(a)** and **D2(a)** were approved on 2026-12-16 with "Approve and build".
- **D3** was decided on 2026-12-16: wait for NSE's reply to the D4 email. Nothing is
  built for prices until NSE answers. The scorecard (I5) needs this choice revisited
  then.
- **D4:** the email was drafted on 2026-12-16 in `docs/ipo/nse_permission_request.md`.
  The owner kept all five requests and sends it from their own email.

The original options follow.

- **D1. Documents** (needed for I2):
  - **(a) Recommended:** download a document only when you ask for a specific IPO,
    one at a time, at a polite pace.
  - (b) Download every IPO document automatically as it appears.
  - (c) Wait for NSE's written permission (D4).
- **D2. Live subscription figures:**
  - **(a) Recommended now:** you record snapshots (§6).
  - (b) Ask NSE for permission to read the bid data automatically.
  - (c) A licensed source, if your broker's API provides one.
- **D3. Scorecard prices** (needed by I5): your broker's API, files you download from
  NSE yourself and import, or NSE's written permission.
- **D4. Permission letter:** whether to write to NSE asking for permission covering
  RSS polling, linked documents and IPO bid data for personal, non-commercial
  research. I can draft it; you send it.
- **Telegram (I2):** you create the bot in Telegram's BotFather and put its token in
  a local `.env` file. I never handle the token.

## 11. As built: phase I1a (2026-12-16)

### 11.1 Where the code lives

| Path | What |
|---|---|
| `catalystiq/ipo/config.py` | Paths, the two approved feed URLs, the `IPO1` marker |
| `catalystiq/ipo/db/` | `connect_ipo()`, migration runner, migration `i0001_watcher` |
| `catalystiq/ipo/watcher/` | Feed parser, identity rules, classifier v1, timeline, repository, run |
| `catalystiq/ipo/snapshots.py` | Owner-captured subscription snapshots and point-in-time reads |
| `catalystiq/ipo/report.py`, `__main__.py` | Read-only views and the command line |
| `tests/ipo/` | 213 tests; fixtures are unmodified NSE feed copies, pinned by `MANIFEST.json` |

The full suite has 550 tests: the 337 existing ones plus the 213 IPO tests. All pass.
No existing file was edited.

### 11.2 Refinements made while building

- **Inserts.** Inserts use `ON CONFLICT ... DO NOTHING`, never `INSERT OR IGNORE`.
  OR IGNORE would also skip rows that break a CHECK rule, silently. A test proves
  that bad rows fail loudly.
- **Board.** Issues have no stored board. The board comes from NSE's listing or
  trade-for-trade notices and shows as `unknown` until one arrives.
- **Pipeline.** Draft offer documents, and documents with an unknown code, belong to
  the company only, not to an issue.
- **Order within a run.** Offer_Documents is processed before Circulars. A listing
  notice therefore affects later runs' documents, not documents in the same run. In
  practice this cannot matter: the Circulars feed lists only one day, and the
  post-listing documents it affects arrive days later.
- **Gaps in the daily feed.** Circulars with no item in common with the previous
  fetch count as a possible gap only within the same IST day, so the midnight
  rollover is not flagged.
- **Storage failures.** A storage failure rolls back that feed's changes, marks its
  fetch row `error/storage`, and stops the run with the error.
- **Migrations.**
  - A dry run never creates the database file.
  - Backups use the main runner's helper, so the files are named
    `catalystiq_pre_v{N}_…`. They go in `data/backups/ipo/`.
- **Run lock.**
  - `migrate` and `snapshot add` wait up to 30 seconds for the lock.
  - `watch` skips at once (exit 4).
  - During tests, the test suite holds the lock on `data/ipo.db`.

### 11.3 The first live run (16-Dec-2026, 00:50 IST)

- **Database.** `migrate --create` made `data/ipo.db`: 11 tables, 26 triggers,
  marker `IPO1`, integrity and foreign-key checks ok. The file is git-ignored.
- **Offer_Documents.** Status ok.
  - 17 items: 11 IPO documents, 5 other documents and 1 empty item. The empty item
    is NSE's own and is flagged `malformed_item`.
- **Circulars.** 32 items, 6 of them IPO notices.
  - Marked `stale`: NSE last rebuilt it at 23:50 IST.
  - At 00:50 IST it still listed 15-Dec's circulars. The list resets when NSE
    rebuilds it, not exactly at midnight.
- **Timeline.**
  - 12 companies, 7 issues and 17 events.
  - 5 companies have a draft offer document on file.
  - 17 document links were registered. None were downloaded.
- **Main collector.** Unaffected: still on, and its run at 00:51 IST finished
  normally.

### 11.4 Open points

- **Closed 2026-12-16 (owner approved): the main code did not check the `IPO1` marker.**
  - The main `migrate_database()` and `connect()` now refuse any file whose
    application_id is set, before writing anything.
  - Tests: `tests/test_foreign_database_guard.py` and
    `tests/ipo/test_ipo_isolation.py`.
  - The original note follows.
- **The main migrator does not check the `IPO1` marker.**
  - What happens today: if it were pointed at `data/ipo.db` by mistake, it fails, the
    change is rolled back, and the content is verified unchanged. It does leave a
    backup copy in `data/backups/`.
  - A test pins this behaviour (`tests/ipo/test_ipo_isolation.py`).
  - The fix is a three-line refusal in `catalystiq/database/migrator.py`. That file
    is existing code, so it needs the owner's approval.
- **The 30-minute staleness threshold** (now also the `health` verdict "delayed") applies to both feeds. A few days of fetch
  logs will show how often NSE rebuilds each feed, so the threshold can be tuned.
