"""AI-first review: which AI suggestions the person should look at first, and an honest scorecard.

Three kinds of judgement, never mixed:
  * AI suggestion   - provisional, unchecked (data/ai_predictions.db, attempts);
  * your check      - you saw the AI's answer and kept or changed it (data/ai_predictions.db, reviews);
  * blind label     - made on the Label filings page without seeing any AI answer (data/labels.db).

The scorecard keeps them apart:
  1. agreement      - AI against the keyword rules (rules-v1). Two methods agreeing does not show that
                      either is right, so this is never called accuracy.
  2. your checks    - how often you kept the AI's answer. You saw it first, so this is not an independent test.
  3. reference      - AI against blind labels made before you checked that filing, on the test filings only.
                      The only number here that can be called accuracy, and only against your own judgement;
                      the market's reaction is a later, more objective test.
"""
from __future__ import annotations

import math

from catalystiq.importance import annotate as A
from catalystiq.importance import rules as R
from catalystiq.importance.labels import IMPORTANCE

REASONS = {
    "no_answer": "No usable AI answer",
    "significant": "Possibly significant",
    "uncertain": "AI unsure",
    "disagree": "AI and keyword rules disagree",
    "short_quote": "Short quote: check it",
}
SIGNIFICANT_CATEGORIES = {"Financial results", "Order or contract", "Merger, acquisition or demerger",
                          "Fund raising", "Default, insolvency or fraud", "Legal or regulatory action"}
MIN_REFERENCE = 30            # fewer blind labels than this: show the count, but say it is too few to judge


def flags(suggestion: dict | None, rules_guess: str, asked: bool = True, subject: str | None = None) -> list[str]:
    """Why a filing should be looked at, most pressing first. Empty: routine, still unchecked."""
    if suggestion is None:
        return ["no_answer"] if asked else []
    out = []
    if suggestion["importance"] == "high" or suggestion["event_category"] in SIGNIFICANT_CATEGORIES:
        out.append("significant")
    if suggestion["importance"] == "unclear" or suggestion["confidence"] == "Low":
        out.append("uncertain")
    if {suggestion["importance"], rules_guess} == {"high", "low"}:
        out.append("disagree")
    if A.short_quote(suggestion.get("evidence_quote"), subject):     # output-v2 keeps these, for a person to check
        out.append("short_quote")
    return out


def queue(rows: list[dict], suggestions: dict, reviews: dict, unanswered: set[int]) -> list[dict]:
    """Every sampled filing with its suggestion, flags and check, in the order to look at them:
    unchecked and flagged first (most pressing reason first), then unchecked routine ones, then checked ones."""
    order = list(REASONS)
    items = []
    for r in rows:
        ann_id = r["announcement_id"]
        s = suggestions.get(ann_id)
        f = flags(s, R.predict(r.get("subject")), asked=ann_id in unanswered, subject=r.get("subject"))
        items.append({"row": r, "suggestion": s, "flags": f, "review": reviews.get(ann_id),
                      "rules": R.predict(r.get("subject"))})

    def key(it):
        checked = it["review"] is not None
        first = order.index(it["flags"][0]) if it["flags"] else len(order)
        return (checked, not it["flags"], first, it["row"]["position"])
    return sorted(items, key=key)


def independent_labels(labels_conn, first_reviewed: dict[int, str]) -> dict[int, str]:
    """Blind labels that count as independent of the AI: for each filing, the newest label made before the
    person's first check of that filing (a filing never checked keeps its newest label)."""
    out = {}
    for ann_id, importance, at in labels_conn.execute(
            "SELECT announcement_id, importance, labelled_at FROM labels ORDER BY id"):
        cutoff = first_reviewed.get(ann_id)
        if cutoff is None or at < cutoff:
            out[ann_id] = importance
    return out


def _rate(hits: int, n: int) -> dict:
    p = hits / n if n else None
    margin = 1.96 * math.sqrt(p * (1 - p) / n) if n else None
    return {"hits": hits, "n": n, "rate": p, "margin": margin, "enough": n >= MIN_REFERENCE}


def scorecard(rows: list[dict], suggestions: dict, reviews: dict, blind: dict[int, str]) -> dict:
    by_id = {r["announcement_id"]: r for r in rows}
    ai = {i: s["importance"] for i, s in suggestions.items() if i in by_id}
    rules = {i: R.predict(by_id[i].get("subject")) for i in by_id}

    graded = [i for i, v in ai.items() if v in IMPORTANCE]         # rules never say Can't tell
    agreement = _rate(sum(ai[i] == rules[i] for i in graded), len(graded))

    checked = [v for i, v in reviews.items() if i in by_id and v["decision"] != "no_suggestion"]
    kept = _rate(sum(v["decision"] == "kept" for v in checked), len(checked))

    test = {i for i, r in by_id.items() if r["split"] == "test"}
    ref_ids = [i for i in test if blind.get(i) in IMPORTANCE and i in ai]
    ai_levels = [i for i in ref_ids if ai[i] in IMPORTANCE]
    reference = {
        "blind_labels": sum(1 for i in test if i in blind),
        "blind_cant_tell": sum(1 for i in test if blind.get(i) == "unclear"),
        "ai_cant_tell": len(ref_ids) - len(ai_levels),
        "ai": _rate(sum(ai[i] == blind[i] for i in ai_levels), len(ai_levels)),
        "rules": _rate(sum(rules[i] == blind[i] for i in ai_levels), len(ai_levels)),   # same filings
    }
    return {"total": len(rows), "suggested": len(ai), "checked": len(checked),
            "agreement": agreement, "kept": kept, "reference": reference}


def pct(x) -> str:
    return "-" if x is None else f"{x:.0%}"


def rate_text(r: dict) -> str:
    if not r["n"]:
        return "-"
    return f"{pct(r['rate'])} ({r['hits']} of {r['n']}, ±{r['margin'] * 100:.0f} points)"


def format_scorecard(s: dict) -> str:
    ref = s["reference"]
    lines = [f"AI suggestions: {s['suggested']} of {s['total']} filings. Checked by you: {s['checked']}.", "",
             "1. Agreement with the keyword rules (rules-v1) - not accuracy",
             f"   {rate_text(s['agreement'])}",
             "   Two methods agreeing does not show that either is right.", "",
             "2. Your checks - not accuracy",
             f"   you kept the AI's answer: {rate_text(s['kept'])}",
             "   You saw the AI's answer first, so this is not an independent test.", "",
             "3. Reference accuracy - test filings, blind labels made before checking"]
    if not ref["ai"]["n"]:
        lines.append("   Not measured yet. It needs labels made without seeing the AI (viewer: Label filings).")
    else:
        lines.append(f"   AI matches your blind label:  {rate_text(ref['ai'])}")
        lines.append(f"   rules-v1 on the same filings: {rate_text(ref['rules'])}")
        lines.append(f"   left out: {ref['blind_cant_tell']} you marked Can't tell, {ref['ai_cant_tell']} the AI did")
        if not ref["ai"]["enough"]:
            lines.append(f"   Fewer than {MIN_REFERENCE} filings: too few to judge.")
    lines.append("   Your labels are a reference, not objective truth; the market's reaction is a later test.")
    return "\n".join(lines)

