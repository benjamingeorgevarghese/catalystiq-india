"""The rules baseline: a filing's importance from NSE's subject line alone.

This is the score any AI classifier has to beat. It is deliberately simple and it never reads the
filing's text, which is exactly its weakness: subjects such as "Updates", "General Updates" or
"Press Release" say nothing about what happened, so the rules fall back to the default.

Written on 19 Dec 2026, before any filing was labelled, and frozen from then on, so it is never tuned
to the answer key. A change means a new RULES_VERSION and a fresh score.

How it works: the subject is lower-cased, then the rules are tried in order and the first rule with a
phrase that appears in the subject wins. No subject, or no match, gives DEFAULT.
"""
from __future__ import annotations

RULES_VERSION = "rules-v1"
DEFAULT = "low"

RULES: tuple[tuple[str, tuple[str, ...]], ...] = (
    # Routine paperwork that could otherwise match a "high" word below (e.g. "Payment of Interest and Principal").
    ("low", ("trading window", "newspaper", "security cover", "redemption", "payment of interest",
             "record date", "shareholders meeting", "shareholders' meeting", "postal ballot",
             "analyst", "investor meet", "con. call", "certificate", "compliance", "loss of share",
             "duplicate share", "esop", "esos", "esps", "insider trading", "regulation 74(5)")),
    ("medium", ("clarification",)),
    ("high", ("orders/contracts", "order", "contract", "acquisition", "amalgamation", "merger", "arrangement",
              "fund raising", "buy back", "buyback", "delisting", "open offer", "takeover", "substantial acquisition",
              "insolvency", "default", "fraud", "action(s) taken", "action initiated", "orders passed",
              "financial result", "resignation of statutory auditor", "resignation of auditor")),
    ("medium", ("outcome of board meeting", "board meeting", "press release", "change in director", "kmp",
                "auditor", "resignation", "credit rating", "allotment", "dividend", "bonus", "split", "rights",
                "litigation", "dispute", "investor presentation", "capital")),
)


def predict(subject: str | None) -> str:
    text = (subject or "").lower()
    for level, phrases in RULES:
        if any(p in text for p in phrases):
            return level
    return DEFAULT


def predict_all(rows: list[dict]) -> dict[int, str]:
    """Rules prediction for each sample row (keyed by announcement id)."""
    return {r["announcement_id"]: predict(r.get("subject")) for r in rows}
