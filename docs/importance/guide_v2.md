# guide-v2 (final)

Status: approved by the user and frozen on 2026-12-20 (rule 3 = option A; director changes without a name are
Medium). Not in the app yet: guide-v1 stays there until sample-v2 is drawn. guide-v2 is used only for new filings
(sample-v2); the 91 labels made under guide-v1 are not relabelled. Any change after this is guide-v3.

## Why a v2

In the candidate-v1 evaluation, most disagreements among the person, Qwen, ChatGPT and the keyword rules came from
one gap in guide-v1: many filings name an event only in NSE's subject ("Acquisition", "Bagging/Receiving of
orders/contracts", "Outcome of Board Meeting") and say nothing else. guide-v1 does not say whether that counts as
"saying what happened". The person's own two blind passes disagreed on these too (e.g. order filings went from Low
to Medium on the re-check).

## Levels (meaning unchanged from v1)

- **High**: a shareholder would want to know today.
- **Medium**: worth knowing, but rarely news on its own.
- **Low**: routine paperwork.
- **Can't tell**: the text and the subject do not name what happened.

## Rules, applied in order

1. **Nothing named → Can't tell.** Use it only when the event itself cannot be identified from the subject or the
   text: "Updates", "General Updates", "Disclosure under Regulation 30", "Amendment(s)", "Other", an "Outcome of
   Board Meeting" that does not say what was decided. A missing detail about an identifiable event (who, how much)
   is never a reason for Can't tell: rule 3 and the table decide those.
   (Exception: if the subject alone is a Low kind, e.g. "Record Date Updates", it is Low.)
2. **Always serious → High, even with no details.** Insolvency or CIRP (any step), default on debt, fraud,
   delisting, open offer or takeover of control, amalgamation or merger, demerger, a regulator's action against the
   company or its management.
3. **Named but no details, for a High kind → Medium.** If the event is a High kind in the table below but nothing
   says how big or who (order or contract of unstated value, acquisition of an unnamed target, sale or disposal of
   an unnamed unit, fund raising with no amount, disruption of operations with no cause or extent), label it
   **Medium**: something real happened, but nothing shows it is large.
4. **Details given → judge the details.** A stated size, party or effect decides between High and Medium (for
   example an order worth a large share of the company's revenue is High; a small one is Medium).
5. **Follow-up steps of an earlier event → Low**, unless rule 2 applies: closure or post-announcement of a buyback,
   record dates, creditor-meeting schedules outside insolvency, utilisation statements, transcripts and recordings.

## Kinds (where v1 was silent or unclear)

| Kind | Level |
|---|---|
| Orders/contracts, acquisitions, sale or disposal of a unit, fund raising (QIP, rights, preferential issue) | High with details; Medium if no details (rule 3) |
| Financial results | High |
| Key person (CEO, MD, CFO, auditor) leaving | High; any other director or KMP change, or a change or retirement that does not say who: Medium |
| Credit rating (new, upgrade, downgrade, reaffirmation), ESG rating | Medium |
| Exchange clarification / news verification and the company's reply | Medium (High only if the reply confirms a High event) |
| Pending litigation or dispute | Medium if named; High if the text shows it is large |
| Name or registered-office change | Low (name change with a business change: Medium) |
| ESOP / stock-option grants or exercise | Low |
| Commencement of commercial production or a new plant | Medium |
| Agreements (MoU, service agreement), named or not | Medium |
| Press release | Judge by what its title says; a title that names nothing: Can't tell |
| Trading window, newspaper copies, certificates, meeting notices, analyst-meet schedules, record dates, interest or redemption payments, insider-trading forms, security cover, IEPF transfers, ALM statements | Low |

## Decision record (2026-12-20)

Rule 3 had two options; the user chose **A**:

- **A (chosen)**: a High kind with no details is **Medium**. It matches the user's re-check labels (two order
  filings and a sale of a unit moved to Medium) and avoids alerting High on filings whose size is unknown.
- **B**: a High kind with no details is **High** (rate by the category alone). Simpler, but it marks every
  "Bagging/Receiving of orders" filing High, whatever its size.

Chosen: A. Also changed before freezing: a director or KMP change that does not say who is Medium (the event is
known, only the person is not), not Can't tell; the same principle makes an "Agreements" filing that does not
say with whom Medium.

## Evaluating candidate-v2 (plan)

- **New filings only.** A new sample (sample-v2) is drawn from filings published after candidate-v1 was frozen
  (on or after 2026-12-21), none of them in sample-v1. The collector adds roughly 1,000+ company filings each
  weekday, so a week is ample.
- **Its own practice and test halves.** Prompt and rule changes are tried on sample-v2's practice half only; the
  test half is labelled blind under guide-v2 first, then candidate-v2 is frozen and run on it once.
- **Same measures as v1:** same level, important filings missed, unnecessary alerts, labeller consistency (a blind
  re-check of part of the test half), with candidate-v1 and the keyword rules run on the same new filings as the
  baselines. Candidate-v1 running on new filings is a fresh measurement, not a change to its frozen results.
- **Labelling pace:** about 25-30 seconds a filing, in sittings of about 30 filings, so the reference does not drift.
