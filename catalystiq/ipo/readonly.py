"""The IPO package's only public face for the CatalystIQ viewer (decision D1).

Every function takes an open connection from `open_readonly()` and returns plain dicts, lists,
strings, numbers, dates and aware datetimes. Nothing here writes, imports Streamlit, or imports
the viewer; no `sqlite3.Row` leaves this module. Wording, ordering and arithmetic come from the
same functions the Terminal commands use, so the page and `python3 -m catalystiq.ipo` agree.
Text taken from the database (company names, quotes) is returned exactly as stored.
"""
from __future__ import annotations

import os
import sqlite3
from datetime import date, datetime, timedelta
from pathlib import Path

from catalystiq.ipo import config, health
from catalystiq.ipo.db import IpoSchemaError, connect_ipo
from catalystiq.ipo.docs.extract import FIELDS, current_facts, details_by_field
from catalystiq.ipo.docs.report import DOC_LABELS, document_rows, stored_info
from catalystiq.ipo.docs.views import (ROWS, agreed_values, arithmetic_results, ist_text, quote_groups, row_data,
                                       upcoming_data, why_no_details)
from catalystiq.ipo.report import EVENT_LABELS, issue_events, issues_overview, recent_events, table_counts
from catalystiq.ipo.snapshots import effective_snapshots
from catalystiq.ipo.watcher.store import from_utc_iso

ENV_VAR = "CATALYSTIQ_IPO_DB"
FEED_LABELS = {"Offer_Documents": "Offer documents", "Circulars": "Circulars"}
_LEVEL_NAMES = {0: "good", 1: "warn", 2: "critical"}


class IpoUnavailable(Exception):
    """The IPO database cannot be shown. `command` is what to run to fix it, when there is one."""

    def __init__(self, message: str, command: str | None = None):
        super().__init__(message)
        self.command = command


def ipo_db_path() -> Path:
    return Path(os.environ.get(ENV_VAR) or config.IPO_DB_PATH)


def open_readonly(path: str | Path | None = None) -> sqlite3.Connection:
    """The IPO database, opened read-only (SQLite mode=ro): any write raises OperationalError."""
    target = Path(path) if path else ipo_db_path()
    try:
        return connect_ipo(target, read_only=True)
    except IpoSchemaError as exc:
        text = str(exc)
        command = ("python3 -m catalystiq.ipo migrate --create" if "does not exist" in text else
                   "python3 -m catalystiq.ipo migrate" if "schema v" in text else None)
        raise IpoUnavailable(text, command) from exc
    except sqlite3.DatabaseError as exc:
        raise IpoUnavailable(f"{target} could not be read as an IPO database: {exc}") from exc


def _at(dt: datetime | None) -> datetime | None:
    return None if dt is None else dt.astimezone(config.EXCHANGE_TZ)


def _row_time(row: sqlite3.Row | None, *columns: str) -> datetime | None:
    if row is None:
        return None
    for column in columns:
        if row[column]:
            return _at(from_utc_iso(row[column]))
    return None


def _day(iso: str | None) -> date | None:
    return date.fromisoformat(iso) if iso else None


def _verified_facts_by_issue(conn: sqlite3.Connection, now: datetime) -> dict[int, list[sqlite3.Row]]:
    by_issue: dict[int, list[sqlite3.Row]] = {}
    for f in current_facts(conn, None, now):
        if f["issue_id"] is not None:
            by_issue.setdefault(f["issue_id"], []).append(f)
    return by_issue


def _check_status(facts: list[sqlite3.Row]) -> str:
    """'pass' when every arithmetic check passes, 'differs' when one does not, 'none' when none could be run."""
    results = arithmetic_results(agreed_values(details_by_field(facts))) if facts else []
    return "none" if not results else "pass" if all(ok for ok, _, _ in results) else "differs"


# ---------------------------------------------------------------- overview and list
def overview(conn: sqlite3.Connection, now: datetime) -> dict:
    counts = table_counts(conn)
    states = [stored_info(conn, r["id"])["downloaded"] for r in document_rows(conn)]
    facts = [f for f in current_facts(conn, None, now) if f["check_status"] == "verified"]
    return {"issues": counts["issues"], "companies": counts["companies"], "events": counts["events"],
            "documents_known": len(states), "documents_downloaded": sum(states), "facts": len(facts),
            "issues_with_facts": len({f["issue_id"] for f in facts if f["issue_id"] is not None}),
            "snapshots": counts["snapshots"],
            "quality_flags": conn.execute("SELECT count(*) FROM ipo_quality_flags").fetchone()[0]}


def issues(conn: sqlite3.Connection, now: datetime | None = None) -> list[dict]:
    """Every IPO, most recently active first."""
    now = now or datetime.now(config.EXCHANGE_TZ)
    by_issue = _verified_facts_by_issue(conn, now)
    docs: dict[int, list[bool]] = {}
    for r in document_rows(conn):
        if r["issue_id"] is not None:
            docs.setdefault(r["issue_id"], []).append(stored_info(conn, r["id"])["downloaded"])
    out = []
    for r in issues_overview(conn):
        facts = by_issue.get(r["id"], [])
        out.append({"id": r["id"], "company": r["display_name"], "isin": r["isin"], "board": r["board"],
                    "first_date": _day(r["first_date"]), "last_date": _day(r["last_date"]),
                    "latest_event": EVENT_LABELS.get(r["last_event"], "?"),
                    "documents_known": len(docs.get(r["id"], [])), "documents_downloaded": sum(docs.get(r["id"], [])),
                    "facts": sum(f["check_status"] == "verified" for f in facts), "checks": _check_status(facts),
                    "snapshots": r["snapshots"]})
    return out


# ---------------------------------------------------------------- events
def _event(r: sqlite3.Row) -> dict:
    board = {"sme": "SME", "mainboard": "mainboard"}.get(r["board"], "")
    return {"date": _day(r["event_date"]), "label": EVENT_LABELS[r["event_type"]], "event_type": r["event_type"],
            "company": r["display_name"], "board": board, "issue_id": r["issue_id"], "link": r["link"],
            "document": r["link"].rsplit("/", 1)[-1] if r["link"] else ""}


def latest_events(conn: sqlite3.Connection, today: date, days: int = 14) -> list[dict]:
    """Events dated in the last `days` days (and undated ones), newest first."""
    return [_event(r) for r in recent_events(conn, today - timedelta(days=days))]


def timeline(conn: sqlite3.Connection, issue_id: int) -> list[dict]:
    """Every current event of one issue, oldest first."""
    return [_event(r) for r in issue_events(conn, issue_id)]


# ---------------------------------------------------------------- facts
def facts(conn: sqlite3.Connection, issue_id: int, at: datetime) -> dict:
    """The checked details of one issue as known at `at`, in the Terminal's row order.

    {has_facts, rows: [{label, state, value, sources, missing, conflicts, quotes}], checks, why_none}.
    `state` is none / conflict / unchecked / ok. A conflict lists every value with its source and
    is never used. Quotes are the stored text, unchanged."""
    current = list(current_facts(conn, issue_id, at))
    if not current:
        ids = [r["id"] for r in document_rows(conn, issue_id)]
        return {"has_facts": False, "rows": [], "checks": [], "why_none": [t.strip() for t in why_no_details(conn, issue_id, ids)]}
    by_field = details_by_field(current)
    rows = []
    for label, fields in ROWS:
        row = row_data(label, fields, by_field)
        row["quotes"] = [{"source": g["source"], "rules": g["rules"], "quote": g["quote"], "unchecked": g["unchecked"]}
                         for g in quote_groups([f for f in current if f["field"] in fields])]
        rows.append(row)
    checks = [{"ok": ok, "word": "ok" if ok else "DIFFERS", "text": what + extra}
              for ok, what, extra in arithmetic_results(agreed_values(by_field))]
    return {"has_facts": True, "rows": rows, "checks": checks, "why_none": []}


def upcoming(conn: sqlite3.Connection, now: datetime, days: int = 14) -> dict:
    """Checked dates in the next `days` days. Issues whose documents disagree on a date are listed apart."""
    data = upcoming_data(conn, now, days)
    dates = []
    for item in data["shown"]:
        values = item["values"]
        band = (f"₹{values['price_band_low']}–₹{values['price_band_high']}"
                if "price_band_low" in values and "price_band_high" in values else "")
        dates.append({"issue_id": item["issue_id"], "company": item["name"], "open_now": item["open_now"],
                      "dates": [{"field": f, "label": FIELDS[f].label, "date": d} for f, d in item["dates"].items()],
                      "price_band": band, "lot": values.get("min_bid_lot", "")})
    return {"today": data["today"], "end": data["end"], "dates": dates,
            "disagreeing": [{"issue_id": i, "company": name} for i, name in data["disagree"]],
            "not_shown": data["not_shown"]}


# ---------------------------------------------------------------- documents
def documents(conn: sqlite3.Connection, issue_id: int | None = None) -> list[dict]:
    out = []
    for r in document_rows(conn, issue_id):
        info = stored_info(conn, r["id"])
        out.append({"id": r["id"], "issue_id": r["issue_id"], "company": r["display_name"],
                    "kind": DOC_LABELS.get(r["doc_type"], r["doc_type"]), "filed": _day(r["filed"]),
                    "downloaded": info["downloaded"], "read": info["read"], "pages": info["pages"],
                    "state": info["text"], "url": r["url"]})
    return out


# ---------------------------------------------------------------- feed health
def feed_health(conn: sqlite3.Connection, now: datetime) -> dict:
    feeds, captures, level = health.evaluate(conn, now)
    return {"feeds": [{"feed": h.feed, "label": FEED_LABELS.get(h.feed, h.feed), "verdict": h.verdict,
                       "level": _LEVEL_NAMES[health.LEVEL[h.verdict]],
                       "last_attempt": _row_time(h.last_attempt, "started_at"),
                       "last_attempt_status": h.last_attempt["status"] if h.last_attempt is not None else None,
                       "last_good": _row_time(h.last_good, "finished_at", "started_at"),
                       "built_at": _row_time(h.last_good, "feed_built_at"),
                       "failures_in_a_row": h.failures_in_a_row, "last_24h": dict(h.last_24h),
                       "paused_until": _at(h.pause.until) if h.pause is not None else None} for h in feeds],
            "pre_midnight": [{"day": day, "captured": ok} for day, ok in captures],
            "level": _LEVEL_NAMES[level], "overall": health.OVERALL[level]}


# ---------------------------------------------------------------- subscription snapshots
def snapshots(conn: sqlite3.Connection, issue_id: int, at: datetime) -> list[dict]:
    """Subscription snapshots recorded for an issue, as known at `at`. Empty until the owner records some."""
    out = []
    for s in effective_snapshots(conn, issue_id, at):
        out.append({"id": s["id"], "as_of": ist_text(from_utc_iso(s["as_of"])),
                    "captured_at": ist_text(from_utc_iso(s["captured_at"])), "source": s["source_ref"],
                    "final": bool(s["is_final"]), "corrects": s["supersedes_snapshot_id"],
                    "rows": [{"category": c, "times_subscribed": r["times_subscribed"], "shares_offered": r["shares_offered"],
                              "shares_bid": r["shares_bid"], "applications": r["applications"]}
                             for c, r in s["rows"].items()]})
    return out
