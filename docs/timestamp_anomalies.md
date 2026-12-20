# Timestamp anomalies (evidence log)

Source timestamps are **never corrected**. `published_at_raw` always holds the exact feed string and
`published_at` its parsed form. Anomalies are recorded as rows in `announcement_quality_flags`.

## 1. Filename clock discrepancy (`ts_filename_12h_discrepancy`) - UNVERIFIED hypothesis
Measured 2026-11-23 over 215 items whose attachment file name embeds a timestamp:

| pubDate hour | filename ~ pubDate (<=3 min) | filename ~ pubDate - 12h | other |
|---|---|---|---|
| 00-11 | 86 | 0 | 5 |
| 12    | 7  | 0 | 0 |
| 13-23 | 20 | 82 | 0 |

Seen in Integrated_Filing_Financials, Related_Party_Trans, Statement_Of_Deviation, Unitholding_Patterns,
Voting_Results, Secretarial_Compliance. The pattern is *consistent with* those producers writing file
names on a 12-hour clock without AM/PM, which would make `pubDate` the reliable side. This is a
hypothesis, not a finding: only NSE can confirm it. The flag is informational; nothing is changed.
Feeds whose file names reflect an earlier original submission (Investor_Complaints, Share_Transfers,
Shareholding_Pattern) differ by days and are deliberately not flagged.

## 2. Exact midnight (`ts_midnight_exact`)
Circulars use RFC-822 `... 00:00:00 +0530`; the source may know only the date. Stored at the precision
the source states (second). `00:01:25` (Shareholding_Pattern) looks like a batch time and is not flagged.

## 3. Corporate_action `pubDate` behaves like a feed-generation stamp (observed; not confirmed by NSE)
Classified in `feed_policies` as `feed_generation`, basis `observed`. Three observations
(fixtures and SHA-256s in `tests/fixtures/corporate_action/MANIFEST.json`):

| Observation | Fetched (IST) | lastBuildDate | pubDate on every item | items |
|---|---|---|---|---|
| fetch 4 | 23-Nov-2026 11:01:59 | 23-Nov-2026 10:01:00 | 23-Nov-2026 10:11:55 | 6 |
| fetch 16 | 23-Nov-2026 12:02:28 | 23-Nov-2026 12:00:59 | 23-Nov-2026 12:11:55 | 7 |
| Phase A capture | 24-Nov-2026 10:52:34 | 23-Nov-2026 18:00:54 | 23-Nov-2026 06:11:49 | 7 |

Established: every item in a build shares one pubDate; it changed with each rebuild while title, link and
description stayed byte-identical; once it was ~9 minutes later than our own download. It is therefore not a
per-announcement publication time.

Consequences in `data/catalystiq.db` before schema v3 (corrected 2026-11-24; an earlier note gave the wrong rows):
* six corporate actions are stored twice: originals 182-187, later copies 471, 472, 470, 468, 466, 467
  (Interarch, Fusion CX, Pashupati, Vraj, Zee, Varvee);
* row 469 (S. P. Apparels, split Rs 10 -> Rs 2, ex-date 10-Dec-2026) is a genuinely new item, first seen in
  fetch 16; it is not a duplicate;
* `ts_future_dated` fired for all 7 rows of fetch 16.

Since schema v3 the feed uses identity algorithm 2 (`corporate_action_content_v2`, see `identity.py`): a rebuild
routes to the existing announcement and its new pubDate is stored in `announcement_variants`. The historical rows
are kept unchanged and flagged `historical_content_duplicate`.

UNVERIFIED hypothesis (recorded, not used by any code): in all three builds the middle field is `11` while
lastBuildDate's minute is `00`/`01`, the hour equals lastBuildDate's hour on a 12-hour clock (18 -> 06), and the
seconds are 4-5 s before lastBuildDate. That is consistent with a generation time written as hour (12-hour, no
AM/PM) : month (November = 11) : second. Only NSE could confirm it; it predicts the middle field reads `12` in
December. This is a separate matter from section 1 (different feeds, different field) and is not evidence for it.
