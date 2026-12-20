# Held-out results for candidate-v1 (2026-12-20)

Candidate: see candidate_v1.md (Qwen3 4B, prompt-v4, output-v2, rules-v1, guide-v1). Run 7, the only test run:
198 of 200 filings answered, 17.4 min (about 5 s a filing), 5 quotes rejected by the checks (3 fixed on retry, 2 left
with no answer), no invented quote accepted.

Reference: 91 blind human labels on test filings (positions 1-129), made before any AI answer was shown. 59 of them
(positions 43-129) were labelled a second time in blind re-check mode; the newest label counts. ChatGPT's labels
(data/exports/chatgpt_batch1.csv, 82 filings, uploaded by the user) are a separate AI candidate, not a reference.

"Important" = the person said High or Medium. "Alert" = a system said High or Medium.

| | Same level | Important filings missed | Unnecessary alerts |
|---|---|---|---|
| Qwen 4B, 91 filings | 43/91 (47%) | 1/22 (the one with no answer) | 29/69 |
| Keyword rules, 91 filings | 39/91 (43%) | 7/22 | 25/69 |
| ChatGPT, its 82 filings | 38/82 (46%) | 2/20 | 24/62 |
| Qwen on the same 82 | 37/82 (45%) | 1/20 | 28/62 |
| Rules on the same 82 | 35/82 (43%) | 7/20 | 23/62 |

Labeller consistency (first vs second blind pass, 59 filings): same level 38/59 (64%), Cohen's kappa 0.41; same
alert call 50/59. Exact-level agreement for any system is limited by this.

Reading: exact levels do not separate the three (differences are well inside the margins). As an alert filter,
Qwen catches 21 of 22 important filings against 15 for the keyword rules, for 4 more unnecessary alerts. Of the 13
labelled filings where Qwen alerts and the rules say Low, the person rated 6 important.

Limits: one labeller; 22 important filings; many filings name an event only in NSE's subject (for example
"Acquisition") and guide-v1 does not say how to rate those, which drives most disagreements for all three systems.
Next candidate (v2) needs guide-v2 and new, unseen filings; these results are not re-run.

Frozen record: run 7 = 1 run row + 203 attempt rows in data/ai_predictions.db (append-only, enforced by triggers); sha256 of that content 237a11af14641ec2f5a7c2089b21f92b9fe05ff8dcd04ea29466295c1a4fc009. Reference labels: the 91 newest pre-review labels on test filings as of 2026-12-20 23:00 IST.
