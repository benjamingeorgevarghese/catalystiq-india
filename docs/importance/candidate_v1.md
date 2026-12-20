# Frozen candidate for the held-out run (candidate-v1, frozen 2026-12-20 14:45 IST)

Fixed before any AI answer exists for a test filing. The 200 test filings are run once with exactly this set-up;
nothing below changes after their results are seen (any change is a new candidate, judged on new filings).

| Part | Version | Fingerprint |
|---|---|---|
| Model | qwen3:4b-instruct-2507-q4_K_M (Ollama 0.18.0, local) | digest 0edcdef34593eac1aa2be9c7d06c432dcf81945adca5eca2f27662c18f168ba0 |
| Prompt + answer checks | prompt-v4 + output-v2 | 53faa6b88bd9eafdad87cf9db3fb5532abd2d929f40f9ed069f3e522513f8fa6 |
| Settings | temperature 0, seed 20261219, num_ctx 4096, num_predict 600 | |
| Keyword baseline | rules-v1 | 5b8ac18b23e4d7474fcd38c2c49ff16ce270c4a9cdaafd3e88bea14d13b73ccd |
| Guide | guide-v1 | |
| Practice run | run 6 (100/100 accepted) | |

Reference labels: 32 blind labels on test filings, made 2026-12-20 14:24-14:42 IST, before any AI answer for a
test filing existed. They are the person's own judgement with guide-v1 and glossary-v1, not objective truth;
32 is a small set (margins of roughly ±15 points).

What the held-out run will report, kept apart: agreement with rules-v1 (not accuracy); agreement with the 32
blind labels (the only reference measure); and behaviour on all 200 (levels, Can't tell, rejected quotes, flags).

**Status: final (2026-12-20).** Evaluated once (run 7); results in heldout_results_v1.md. Not re-run, re-scored or changed; the 91 labelled test filings are spent and are not used to judge any later candidate.
