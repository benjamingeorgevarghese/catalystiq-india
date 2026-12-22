"""What the main database already knows about your holdings. Read-only.

Fund values: every fund house declares its ETFs' net asset value (NAV) through NSE for each working day, and the
collector already stores those notices (subject "Declaration of NAV"). The NAV is the fund's own count of what one
unit is worth that day; the price on the exchange can be a little higher or lower.

Shares: NSE's filings carry no prices, so for a company only its filings are known here.
"""
from __future__ import annotations

import difflib
import json
import re
import sqlite3
from collections import defaultdict
from dataclasses import dataclass
from datetime import date, datetime, timezone
from decimal import Decimal

from catalystiq.viewer import queries as Q

from .holdings import name_key

NAV_SUBJECT = "Declaration of NAV"
_NAV = re.compile(r"\bas on (?P<day>[A-Z][a-z]+ \d{1,2}, \d{4}) is Rs\.?\s*(?P<value>\d[\d,]*(?:\.\d+)?)")
_COMMON = ("limited", "ltd", "the", "fund", "mutual", "etf", "india")
_INTRO = re.compile(r"^.{0,200}? has informed the Exchange (?:about|regarding|that)\s+", re.IGNORECASE)
_SKIP_FIELDS = ("SUBJECT", "SERIES", "FACE VALUE")      # said elsewhere in the alert, or of no use on a phone


@dataclass(frozen=True)
class UnitValue:
    day: date
    value: Decimal


@dataclass(frozen=True)
class Filing:
    id: int
    subject: str
    text: str
    link: str | None


def parse_nav(text: str | None) -> UnitValue | None:
    """'... as on December 21, 2026 is Rs. 102.4288. ...' -> that day and value; None for any other wording."""
    m = _NAV.search(text or "")
    if not m:
        return None
    try:
        day = datetime.strptime(m["day"], "%B %d, %Y").date()
    except ValueError:
        return None
    value = Decimal(m["value"].replace(",", ""))
    return UnitValue(day, value) if value > 0 else None


def names_in_use(conn: sqlite3.Connection) -> dict[str, list[str]]:
    """Every company or fund name in the database, grouped by its comparison key."""
    found: dict[str, list[str]] = defaultdict(list)
    for (name,) in conn.execute("SELECT DISTINCT company_name_clean FROM announcements "
                                "WHERE company_name_clean IS NOT NULL ORDER BY 1"):
        found[name_key(name)].append(name)
    return dict(found)


def similar_names(names: dict[str, list[str]], wanted: str, limit: int = 3) -> list[str]:
    """Names NSE does use that share the most words with `wanted`, closest first."""
    key = name_key(wanted)
    words = [w for w in key.split() if len(w) > 2 and w not in _COMMON]
    shared = {k: sum(w in k for w in words) for k in names}
    best = max(shared.values(), default=0)
    if best == 0 or best * 2 < len(words):
        return []
    closest = sorted((k for k, n in shared.items() if n == best),
                     key=lambda k: -difflib.SequenceMatcher(None, key, k).ratio())
    return [names[k][0] for k in closest[:limit]]


def _marks(items: list[str]) -> str:
    return ",".join("?" * len(items))


def fund_values(conn: sqlite3.Connection, names: list[str]) -> list[UnitValue]:
    """Every value collected for one fund, oldest first. If a day was declared twice, the later notice counts."""
    by_day: dict[date, UnitValue] = {}
    for (text,) in conn.execute(f"SELECT description FROM announcements WHERE company_name_clean IN ({_marks(names)}) "
                                "AND category = ? ORDER BY id", (*names, NAV_SUBJECT)):
        value = parse_nav(text)
        if value:
            by_day[value.day] = value
    return [by_day[day] for day in sorted(by_day)]


def _filing_text(row: sqlite3.Row) -> str:
    """NSE's own words, without '<company> has informed the Exchange about'."""
    pairs = json.loads(row["attributes_json"] or "[]")
    sentence = _INTRO.sub("", Q.free_text(pairs) or "").strip()
    details = [f"{k}: {v}" for k, v in json.loads(row["title_attributes_json"] or "[]") + pairs
               if k and v and v.strip() != "-" and k.upper() not in _SKIP_FIELDS]
    return ". ".join(part.rstrip(". ") for part in [sentence, *details] if part)


def filings_since(conn: sqlite3.Connection, names: list[str], since: datetime) -> list[Filing]:
    """Filings by one company or fund first seen after `since`, oldest first. Daily NAV notices are left out."""
    rows = conn.execute(
        "SELECT id, category, source_feed, attributes_json, title_attributes_json, link FROM announcements "
        f"WHERE company_name_clean IN ({_marks(names)}) AND COALESCE(category, '') <> ? AND first_seen_at >= ? "
        "ORDER BY id", (*names, NAV_SUBJECT, since.astimezone(timezone.utc).isoformat(timespec="microseconds")))
    subjects = {**Q.FEED_SUBJECT, "Corporate_action": "Corporate action"}
    return [Filing(r["id"], r["category"] or subjects.get(r["source_feed"], "New filing"), _filing_text(r),
                   r["link"] if (r["link"] or "").startswith("https://") else None) for r in rows]
