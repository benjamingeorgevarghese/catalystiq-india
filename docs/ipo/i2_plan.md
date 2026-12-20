# I2: IPO documents and issue details

- **Status:** approved and built on 2026-12-18 (steps A and B). §6 records what was built and
  where it differs from this plan.
- **Goal:** for each IPO the watcher tracks, keep its official documents and read the
  basic issue details from them. Every detail carries the page it came from and a quote
  that code has checked against that page.
- **Not included:**
  - Telegram alerts. They move to **I2b**, once you create a bot.
  - AI of any kind.
  - Automatic downloads: documents are downloaded only when you ask, under D1(a).
  - The anchor investor list. Its official source is not confirmed yet.

## 1. What exists now

- The watcher has registered 17 document links, all on nsearchives.nseindia.com:
  - 4 price-band adverts (ADV);
  - 2 final prospectuses (FP);
  - 6 NSE listing and trade-for-trade circulars;
  - 5 draft offer documents, sent as zip files.
- Nothing is downloaded yet.
- No PDF library is installed on this Mac.

## 2. The work, in two steps

### Step A: documents and checkable pages

This step needs no contact with NSE to build and test. Tests use small PDFs and zips
that the tests make themselves.

**Download on demand.** Two commands:
- `python3 -m catalystiq.ipo docs fetch --issue N`
- `python3 -m catalystiq.ipo docs fetch --document ID`

Rules for every download:
- **Allowed links:** only links the watcher found in NSE's official feeds, on
  nsearchives.nseindia.com. Any other address is refused before anything is sent.
- **Politeness:**
  - one file at a time, with a 5-second pause between files;
  - the same identifying User-Agent as the feed reader;
  - at most 3 retries;
  - a refusal from NSE (HTTP 403 or 429) stops the batch.
- **Size limits:** at most 80 MB per file. A zip may hold at most 50 files, and
  at most 300 MB once unpacked.

**Storage.**
- **Where:** each file is stored unchanged under `data/ipo_files/`, named by its
  SHA-256. This folder is outside git.
- **Zips:** the PDFs inside are stored the same way. The names inside the zip are
  never used as paths on disk.
- **Attempts:** every download attempt is logged, failures included.

**Pages.**
- Each PDF's text is read page by page. Each page keeps two numbers: its position in
  the PDF and the page label printed in the document.
- PDFs with no text layer (scans) are flagged, not guessed at.

**Checking quotes.** This is the research spec's verification rule. A detail is
accepted only if code finds its quote on the stated page. Differences in spacing are
ignored. A detail that fails the check is kept aside as "unverified" and never used.

**Database.** A new IPO-database version, `i0002`, adds four tables. It follows the
same rules as `i0001`: a verified backup first, no edits, no deletes.
- files;
- download attempts;
- page text;
- details (facts).

### Step B: issue details from the documents

**What it reads.** For each issue:
- price band, from the lowest price to the highest;
- bid/offer opening and closing dates, and the anchor bidding date;
- minimum bid lot;
- face value;
- fresh issue and offer-for-sale sizes;
- mainboard or SME.

**How.**
- Fixed rules (patterns over the page text). No AI.
- Each detail stores:
  - its document's SHA-256;
  - the page index and label;
  - a verbatim quote;
  - the rule that matched;
  - the extractor version;
  - the time.
- When two documents disagree, both are kept and the conflict is flagged. Nothing is
  overwritten, so every past state can be looked up.

**Why it needs real documents.** The rules have to be written against how NSE's
adverts and prospectuses actually word these details.
- So step B starts by downloading the current IPOs' 4 adverts and 2 prospectuses. That
  is 6 files.
- Tests keep only short page-text excerpts, not whole documents.

**Commands:**
- `python3 -m catalystiq.ipo details --issue N`: the details, each with its page and
  check status.
- `python3 -m catalystiq.ipo upcoming`: IPOs opening or closing in the next days, from
  checked dates only.

## 3. What does not change

- The main collector, its database, the viewer and B2/m0004.
- The feeds watched, the IPO schedule, and the existing IPO tables.
- No commits.

## 4. Tests

- **Downloads:** the allowlist, size and zip limits, pauses, retries, and stopping on a
  refusal. A stand-in fetcher is used, so tests never contact NSE.
- **Storage:** content addressing and the logging of every attempt.
- **Pages:** page text and labels, and flagging PDFs that have no text.
- **Quote checks:**
  - passing and failing quotes;
  - spacing differences;
  - the wrong page.
- **Step B:** the rules, against the saved excerpts; conflicts between documents; and
  `upcoming` using checked dates only.
- **Database:** the `i0002` migration, including its backup and rollback.
- **Isolation:** the import allowlist gains only `requests` and `pypdf`, and the real
  databases are left unchanged.

## 5. Decisions for you

1. **Approve this plan.**
2. **Install `pypdf`** (BSD licence, pure Python, a few hundred KB from PyPI) and add
   it to `requirements.txt`.
3. **Download the 6 files for step B now.** These are the 4 adverts and 2 prospectuses
   of the current IPOs, downloaded on demand under D1(a). The exact sizes are shown
   as they download, each capped at 80 MB.

## 6. As built (2026-12-18)

The four decisions above were approved on 2026-12-18. Both steps were built and run on the
real data the same day. The IPO database is now at schema v3. Each upgrade took a
verified backup first and checked that every existing row was unchanged.

### Step A: differences from the plan

- `i0002` adds **six tables, not four**: downloads, files, zip members, readings, pages
  and facts. Zip entries and PDF readings got their own tables, so that each one is
  recorded.
- Downloads use the feed reader's own fetcher, with an 80 MB limit, rather than a separate
  HTTP client. It has the same User-Agent, 3 retries and 20-second timeout.
- **Locks.** Document commands hold their own lock (`ipo.db.docs.lock`), so a long download
  never makes a scheduled watch skip. `migrate` takes both locks.
- **The watcher never loads the PDF code.** A missing or broken `pypdf` cannot stop the
  feeds. A test checks this.
- **Politeness gate:**
  - no batch while a feed is paused;
  - no new batch for an hour after NSE refuses a download (HTTP 403 or 429);
  - at most 10 documents per batch.

### The six approved downloads (18-Dec, 01:30-01:31 IST)

| # | Document | Size | Pages read |
|---|---|---|---|
| 6 | Mehta Hitech notice | 30.6 MB | 3 pages, **no text** (a scan) |
| 7 | Milestone Gears notice | 0.7 MB | 2 |
| 8 | InCred Holdings notice | 0.8 MB | 2 |
| 10 | Veritas Finance notice | 0.8 MB | 2 |
| 9 | Social Worth Technologies prospectus | 9.8 MB | 540 |
| 11 | Lalbaba Engineering prospectus | 16.4 MB | 579 |

- **The four "adverts" (ADV) are basis-of-allotment notices**, published after the issue
  closed. They are not price-band adverts. They state the final price, the dates and the
  sizes, plus each category's subscription and the anchor allocation. Those results are
  material for I3.
- **Mehta Hitech's notice is a scan**, so nothing can be read from it. Reading scans (OCR)
  is not part of I2.
- **No page labels.** None of the six PDFs declares page labels, so every detail cites its
  page number in the PDF.

### Step B: as built

- **New table.** `i0003` adds one table, `ipo_extraction_runs`. Each row records which rules
  version read which document's pages, when, and how many details it found.
  - Every rules fact must belong to a run.
  - For each document file, the views use the latest run at or before the time asked
    about. So `details --at` shows exactly what was known then.
  - Newer rules never mix with older ones, and nothing is overwritten.
- **Rules v1.** 16 rules cover 17 fields:
  - the board;
  - the price band;
  - the final offer price and the anchor offer price;
  - the face value and the minimum bid lot;
  - the anchor bidding, opening, closing and trading dates;
  - the offer, fresh issue and offer-for-sale sizes, each in shares and in rupees.
- **How the rules read.** They read only a document's first 30 pages: the cover, the summary
  and the definitions. Later sections describe other companies' issues, for example the
  lead managers' track record.
- **Results on the real documents.** 72 details came from the 5 documents that have text,
  and all 72 passed the page check. No two documents disagree. In all five, the fresh issue
  plus the offer for sale equals the total offer, in both shares and rupees.
- **Commands:**
  - `docs extract`: reads stored pages that the current rules have not yet read.
  - `details --issue N [--at "YYYY-MM-DD HH:MM"]`: each detail with its document, page and
    quote, plus the arithmetic checks.
  - `upcoming [--days N]`: checked dates only.
  - `docs fetch` now runs the rules on its own, after reading the pages.
- **Not covered yet,** because no stored document uses this wording:
  - price-band adverts published before an issue opens;
  - red herring prospectuses;
  - SME issues;
  - scans.

  Each needs a document of that kind, and every download needs the owner's OK.
- **`upcoming` shows nothing today.** All six IPOs have closed. The newer documents are
  registered but not downloaded: those of Oravel Stays and Atomberg Technologies, and new
  adverts for Lalbaba Engineering and Social Worth Technologies.
- **Tests.** The full suite has 794 tests, all passing. The rule tests use short excerpts
  copied from the real pages (`tests/ipo/excerpts.py`), never whole documents.

