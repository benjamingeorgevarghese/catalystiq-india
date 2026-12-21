# sample-v2: new filings for candidate-v2

Fixed in code (catalystiq/importance/labels.py, SAMPLES) on 2026-12-20, before any of its filings existed.

| | sample-v1 | sample-v2 |
|---|---|---|
| Filings | company filings to 19 Dec 2026 | company filings published 21-27 Dec 2026 (IST dates, inclusive) |
| Can be drawn | drawn 2026-12-19 | from 28 Dec 2026 (refused before) |
| Size | 150 random + 150 spread; one third practice | same |
| Seed | 20261219 | 20261228 |
| Labels file | data/labels.db | data/labels_v2.db |
| Guide | guide-v1 | guide-v2 (docs/importance/guide_v2.md) |
| State | frozen: no new labels (the reference for candidate-v1) | current |

Why the days: candidate-v1 was frozen on 2026-12-20, so no filing from 21 Dec on has been looked at or tuned on.
No sample-v1 filing can appear (sample-v1 ends on 19 Dec).

How it is used:
1. From 28 Dec, draw it: viewer, Label filings (pick sample-v2), or `python3 -m catalystiq.importance sample`.
2. Label the test filings blind under guide-v2, about 30 at a sitting, before any AI answer is looked at. Practice
   filings may be labelled too: they are what candidate-v2 is tuned on.
3. Tune candidate-v2 on the practice half only; freeze it; run it once on the test half
   (`ai run --split test`, which refuses until a full practice run with the same set-up exists on sample-v2).
4. Run candidate-v1 (its frozen set-up) and the keyword rules on the same sample-v2 filings as baselines.
5. Report same level, important filings missed, unnecessary alerts, and labeller consistency on a blind re-check.

Review and scoring with several candidates: the Review AI suggestions page shows one set-up at a time (model,
prompt, answer checks and settings, so its practice and test runs together). It starts on the set-up you last
checked, or the newest before any check. `ai score --run N` scores the set-up run N belongs to, and refuses to mix
set-ups without it.
