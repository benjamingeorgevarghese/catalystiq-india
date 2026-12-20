"""Scorecard: how often a classifier agrees with the person's labels.

Filings labelled "Can't tell" are left out of the score (they are counted and reported): neither the
rules nor an AI can be right or wrong about a filing whose text does not say what happened.

Numbers, in plain words:
  * agreement: share of filings where the classifier gave the same importance as the label;
  * for each level, "caught" (recall): of the filings you labelled that level, how many it also gave
    that level; and "right when it says so" (precision): of the filings it gave that level, how many
    you also labelled that level. For "high", caught = important filings not missed, and
    right-when-it-says-so = few false alarms.
"""
from __future__ import annotations

from catalystiq.importance.labels import CHOICE_NAMES, IMPORTANCE


def score(gold: dict[int, str], predicted: dict[int, str]) -> dict:
    ids = sorted(i for i, g in gold.items() if g in IMPORTANCE and i in predicted)
    unclear = sum(1 for g in gold.values() if g == "unclear")
    confusion = {g: {p: 0 for p in IMPORTANCE} for g in IMPORTANCE}
    for i in ids:
        confusion[gold[i]][predicted[i]] += 1
    levels = {}
    for level in IMPORTANCE:
        tp = confusion[level][level]
        said = sum(confusion[g][level] for g in IMPORTANCE)
        actual = sum(confusion[level].values())
        levels[level] = {"labelled": actual, "predicted": said, "both": tp,
                         "recall": tp / actual if actual else None,
                         "precision": tp / said if said else None}
    correct = sum(confusion[g][g] for g in IMPORTANCE)
    return {"scored": len(ids), "unclear": unclear, "correct": correct,
            "agreement": correct / len(ids) if ids else None, "levels": levels, "confusion": confusion}


def pct(x: float | None) -> str:
    return "-" if x is None else f"{x:.0%}"


def format_score(title: str, s: dict) -> str:
    lines = [title, f"  scored {s['scored']} filings ({s['unclear']} labelled Can't tell, left out)"]
    if not s["scored"]:
        return "\n".join(lines + ["  nothing to score yet"])
    lines.append(f"  agreement {pct(s['agreement'])} ({s['correct']} of {s['scored']})")
    lines.append(f"  {'level':<8}{'labelled':>9}{'caught':>8}{'right when it says so':>23}")
    for level in IMPORTANCE:
        v = s["levels"][level]
        lines.append(f"  {CHOICE_NAMES[level]:<8}{v['labelled']:>9}{pct(v['recall']):>8}{pct(v['precision']):>23}")
    lines.append("  rows = your label, columns = classifier:  " + "  ".join(CHOICE_NAMES[p] for p in IMPORTANCE))
    for g in IMPORTANCE:
        lines.append(f"    {CHOICE_NAMES[g]:<8}" + "".join(f"{s['confusion'][g][p]:>8}" for p in IMPORTANCE))
    return "\n".join(lines)
