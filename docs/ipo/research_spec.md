# IPO analysis: research specification

Status: working specification, 2026-12-15. It preserves the original IPO analysis
framework (the cross-project plan of 2026-12-13 and the owner's requirements of
2026-12-15). Code must not drop any of the five pillars below.

**Missing piece:** the owner's master prompt for listing-gain analysis is not in
this repository. When it is supplied it goes in `docs/ipo/master_prompt.md`, word for
word, and becomes the scoring guide. Where it differs from this file, the master
prompt wins, after the owner reviews the difference.

## Ground rules

- **Personal research tool.** CatalystIQ never places orders or applications.
- **Verdicts stay private.** Any "consider / skip" verdict stays in the owner's
  personal copy. A public version would show facts, warning signs and scores, never
  "apply".
- **Official, authorised data only.** Never invent data. Grey market premium (GMP)
  is unofficial and unregulated, so it is excluded. See `watcher_design.md` §2 for
  which sources are authorised.
- **No promises.** Nothing here forecasts listing gains. Scores describe the facts
  and how similar past IPOs performed, once our own scorecard history exists.

## Who does what

| Layer | Done by | Rule |
|---|---|---|
| Collecting data and extracting facts | Code, plus Claude for extraction | Every fact carries a verifiable page reference (below) |
| Calculations (ratios, growth, valuation multiples, subscription, anchor metrics) | **Deterministic Python** | The same inputs always give the same numbers |
| Scoring and the consider/skip call | **Configurable rules in Python** (a versioned rules file) | No AI in the decision path |
| Qualitative analysis and plain-language explanations | **Claude** | Every claim cites a page; code checks the citation |
| Open-ended research (later) | Claude agent with guardrails | See "Agent guardrails" |

Build order for the AI layer:
1. A single Claude call first, as the baseline.
2. Then the research agent, which must beat that baseline on the scorecard.

### Agent guardrails

- **Tools:**
  - `search_rhp(section)`
  - `get_peer_financials(company)`
  - `search_news(promoter/company)`. This tool waits on the news-source decision.
  - `get_past_ipos(sector)`
- **Limits:**
  - a cap on steps and on spend per IPO;
  - fixed JSON output;
  - every claim tied to a prospectus page;
  - a timeout that falls back to the plain-code path.

## Page references: the verification rule

A prospectus fact is accepted only if all of the following hold:
1. **It names its document.** The fact names one stored document (by SHA-256) and a
   page. The page is given two ways:
   - the PDF page index (1-based), which is used for checking;
   - the page label printed on that page, which is used for display. RHP page labels
     differ from PDF indexes.
2. **It carries a verbatim quote** from that page.
3. **Code checks the quote.** Code confirms the quote appears in that page's
   extracted text, ignoring differences in whitespace. Facts that fail are kept aside
   (quarantined), shown as unverified, and never used in a score.
4. **It records its provenance:** the extractor version, model, prompt version and
   time.

## The five pillars

Each pillar lists the measures code computes and the questions Claude answers, each
with page citations. Thresholds and weights belong in the rules file, not in code.

### 1. Fundamentals
- **Deterministic:**
  - revenue, EBITDA and profit after tax for the last 3 financial years, plus any
    part-year (stub) period;
  - growth (CAGR);
  - EBITDA and net margins;
  - RoNW / ROE and ROCE;
  - debt-to-equity;
  - operating cash flow versus profit after tax;
  - working-capital days;
  - related-party transactions as a share of revenue;
  - concentration in top customers and suppliers.
- **Qualitative:**
  - business model and how durable it is;
  - drivers of growth and margins;
  - anything in the restated financials, auditor remarks or "emphasis of matter"
    notes.
- **Source:** the RHP's restated financial information, MD&A and business sections.

### 2. Valuation
- **Deterministic:**
  - market value at the upper price band, from shares after the issue × price;
  - P/E (from the latest full-year EPS), EV/EBITDA, P/B and P/S;
  - the premium or discount to the median of the listed peers in the RHP's own
    "Basis for Issue Price" table;
  - the issue price versus the weighted average cost at which promoters and
    pre-IPO investors bought shares, as disclosed in the RHP;
  - fresh issue versus offer for sale (OFS): the share of money going to the company
    versus to selling shareholders;
  - what the fresh money will be used for: growth spending, paying off debt, or
    general corporate purposes.
- **Qualitative:** whether the peer set is a fair comparison, and why the price is or
  isn't justified.

### 3. Institutional demand
- **Deterministic:**
  - subscription multiples by category (QIB, NII split into large and small
    applications, Retail, Employee, Shareholder), as a point-in-time series:
    - one snapshot per capture, never overwritten;
    - the final figures kept separately;
  - QIB demand excluding the anchor portion;
  - application counts;
  - how demand built from day 1 to the last day.
- **Timing rule:** a decision may use only snapshots captured before its cut-off.

### 4. Anchor-book quality
- **Deterministic:**
  - number of anchor investors and the amount they put in;
  - the anchor book by investor type: domestic mutual funds, insurers, foreign
    portfolio investors, AIFs and others;
  - concentration: the share taken by the top 5;
  - names on a quality list the owner configures;
  - the anchor price versus the price band;
  - lock-in expiry dates.
- **Lock-in dates come from the document.** The RHP states the anchor lock-in; under
  current SEBI rules it is typically half for 30 days and half for 90 days after
  allotment. Dates are taken from the document, not hard-coded.
  - The 30-day expiry falls inside the scorecard's 30-day window, so the scorecard
    records it.
- **Source:** the official anchor allocation document. Which official, permitted
  document carries the full anchor list is still to be confirmed (see
  `watcher_design.md`).

### 5. Risk
- **Deterministic:**
  - counts and amounts of outstanding litigation against the company, its promoters
    and directors, from the "Outstanding Litigation" section;
  - contingent liabilities;
  - pledged promoter shares;
  - periods of negative operating cash flow;
  - SME-board flag. SME IPOs carry less disclosure and lower liquidity, so they are
    always flagged.
- **Qualitative:**
  - the most material risk factors;
  - regulatory actions;
  - promoter and group conflicts;
  - dependence on a few customers, suppliers or regions;
  - risk from the objects of the issue, for example when most of the money goes to
    selling shareholders.

## Scoring

- **The rules file.** Rules live in a versioned file (`catalystiq/ipo/rules/*.toml`).
  - Each rule records its id, pillar, inputs, threshold, and kind:
    - **skip gate:** failing it means "skip";
    - **score contributor:** it adds to the pillar's score.
- **Each scoring run stores:**
  - the rules file's SHA-256;
  - the exact input facts and snapshots it used;
  - every computed value;
  - per-pillar scores, flags, and the consider/skip result, with the rules that
    passed or failed.
- **Changing rules never rewrites past scores.** A new rules version means new rows.

## Evaluation: the scorecard

- **Decision snapshot.** At the decision cut-off (the issue's close time), freeze:
  - the facts, the snapshots and the score;
  - the rules file's SHA-256.

  It is immutable from then on.
- **Outcomes** are appended later; they never overwrite the snapshot.
  - **Listing day:** the open (listing) price and the close, against the final issue
    price.
  - **Day 30:** the close on the 30th calendar day after listing. If that day isn't a
    trading day, use the last trading day before it. The trading-day count is stored
    too.
  - **Market-adjusted versions of both,** using the same windows on a broad index.
    Which index is configurable; NIFTY 500 is proposed.
  - Every price records its source, the source file's SHA-256 and the time it was
    captured.
- **Checks:**
  - hand-check accuracy against 15–20 prospectuses the owner has analysed by hand;
  - compare the agent's red flags with weak listings and 30-day underperformance;
  - compare the agent against the single-call baseline;
  - compare the rules' "consider" picks against everything else.

## Open items
- The owner's master prompt, to be added word for word.
- The owner's thresholds and weights for the first rules file.
- The source for the anchor allocation list, and for live subscription figures (see
  `watcher_design.md` §2).
- The price source for the scorecard: this is decision D3 in `watcher_design.md`.
- The news source for `search_news`. This follows the publisher-news decision still
  pending for the stock side.
