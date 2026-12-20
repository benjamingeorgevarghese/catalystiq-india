"""Read-only views of the IPO database for the command line. No writes here."""
from __future__ import annotations

import json
import sqlite3
from datetime import date, datetime, timedelta

from catalystiq.ipo import config
from catalystiq.ipo.db import IPO_LATEST_VERSION
from catalystiq.ipo.snapshots import effective_snapshots
from catalystiq.ipo.watcher.store import from_utc_iso

EVENT_LABELS = {
    "draft_filed": "draft offer document filed",
    "rhp_filed": "red herring prospectus filed",
    "prospectus_filed": "prospectus filed",
    "advertisement_filed": "advertisement filed",
    "other_document_filed": "other IPO document filed (unknown code)",
    "listing_circular": "NSE listing notice",
    "trade_for_trade_circular": "NSE trade-for-trade notice",
}

# An event is shown only through its item's latest classification, so re-classifying an
# item never shows two versions of the same fact.
_CURRENT_EVENT = """c.classifier_version = (SELECT MAX(classifier_version) FROM ipo_item_classifications
                                          WHERE item_id = e.source_item_id)"""

_ISSUE_BOARD = """(SELECT CASE WHEN SUM(c2.board = 'sme') > 0 THEN 'SME'
                               WHEN SUM(c2.board = 'mainboard') > 0 THEN 'mainboard' ELSE 'unknown' END
                   FROM ipo_events e2 JOIN ipo_item_classifications c2 ON c2.id = e2.classification_id
                   WHERE e2.issue_id = {issue})"""


def ist(text_or_dt) -> str:
    dt = from_utc_iso(text_or_dt) if isinstance(text_or_dt, str) else text_or_dt
    return dt.astimezone(config.EXCHANGE_TZ).strftime("%d-%b-%Y %H:%M IST")


def _day(iso: str | None) -> str:
    return date.fromisoformat(iso).strftime("%d-%b-%Y") if iso else "(no date)"


def feed_summaries(conn: sqlite3.Connection) -> list[dict]:
    out = []
    for feed in config.IPO_FEEDS:
        last = conn.execute("SELECT * FROM ipo_fetch_log WHERE feed=? ORDER BY id DESC LIMIT 1", (feed,)).fetchone()
        ok = conn.execute("SELECT * FROM ipo_fetch_log WHERE feed=? AND status IN ('ok','stale') "
                          "ORDER BY id DESC LIMIT 1", (feed,)).fetchone()
        runs = conn.execute("SELECT count(*) FROM ipo_fetch_log WHERE feed=?", (feed,)).fetchone()[0]
        out.append({"feed": feed, "last": last, "last_ok": ok, "runs": runs})
    return out


def table_counts(conn: sqlite3.Connection) -> dict[str, int]:
    """Row counts for the status summary: companies, issues, events, documents, snapshots, and the
    companies with a draft offer document on file ("pipeline")."""
    counts = {name: conn.execute(f"SELECT count(*) FROM {table}").fetchone()[0] for name, table in (
        ("companies", "ipo_issuers"), ("issues", "ipo_issues"), ("events", "ipo_events"),
        ("documents", "ipo_documents"), ("snapshots", "ipo_subscription_snapshots"))}
    counts["pipeline"] = conn.execute(
        "SELECT count(DISTINCT issuer_id) FROM ipo_events WHERE event_type='draft_filed'").fetchone()[0]
    return counts


def format_status(conn: sqlite3.Connection, db_path) -> str:
    lines = [f"IPO database: {db_path} (schema v{IPO_LATEST_VERSION})", "", "Feeds"]
    for s in feed_summaries(conn):
        last, ok = s["last"], s["last_ok"]
        if last is None:
            lines.append(f"  {s['feed']:16s} never fetched")
            continue
        when = ist(last["finished_at"] or last["started_at"])
        if last["status"] == "error":
            lines.append(f"  {s['feed']:16s} last fetch {when}  ERROR ({last['error_kind']}): {last['error']}")
        if ok is not None:
            window = (f"dated {_day(ok['oldest_item_date'])} to {_day(ok['newest_item_date'])}"
                      if ok["oldest_item_date"] else "no dated items")
            built = f"; NSE rebuilt it {ist(ok['feed_built_at'])}" if ok["feed_built_at"] else ""
            gap = "; POSSIBLE GAP since the previous fetch" if ok["gap_suspected"] else ""
            lines.append(f"  {s['feed']:16s} last good fetch {ist(ok['finished_at'])}  {ok['status']:5s} "
                         f"{ok['items_seen']} items, {window}{built}{gap}")
        lines.append(f"  {'':16s} {s['runs']} fetch(es) recorded")
    counts = table_counts(conn)
    pipeline = counts["pipeline"]
    lines += ["", f"Timeline: {counts['companies']} companies, {counts['issues']} issues, {counts['events']} events; "
                  f"{pipeline} companies with a draft offer document on file",
              f"Documents registered (links only, none downloaded): {counts['documents']}",
              f"Subscription snapshots: {counts['snapshots']}"]
    flags = conn.execute("SELECT flag, count(*) FROM ipo_quality_flags GROUP BY flag ORDER BY flag").fetchall()
    total = sum(r[1] for r in flags)
    lines.append(f"Quality flags: {total}" + (" (" + ", ".join(f"{r[0]} {r[1]}" for r in flags) + ")" if flags else ""))
    return "\n".join(lines)


def recent_events(conn: sqlite3.Connection, since: date) -> list[sqlite3.Row]:
    return conn.execute(
        f"""SELECT e.*, s.display_name, s.isin, c.board
            FROM ipo_events e JOIN ipo_issuers s ON s.id = e.issuer_id
            JOIN ipo_item_classifications c ON c.id = e.classification_id
            WHERE {_CURRENT_EVENT} AND (e.event_date >= ? OR e.event_date IS NULL)
            ORDER BY COALESCE(e.event_date, substr(e.detected_at, 1, 10)) DESC, e.id DESC""",
        (since.isoformat(),)).fetchall()


def issue_events(conn: sqlite3.Connection, issue_id: int) -> list[sqlite3.Row]:
    """Every current event of one issue, oldest first (undated ones last)."""
    return conn.execute(
        f"""SELECT e.*, s.display_name, c.board
            FROM ipo_events e JOIN ipo_issuers s ON s.id = e.issuer_id
            JOIN ipo_item_classifications c ON c.id = e.classification_id
            WHERE {_CURRENT_EVENT} AND e.issue_id = ?
            ORDER BY e.event_date IS NULL, e.event_date, e.id""", (issue_id,)).fetchall()


def format_events(conn: sqlite3.Connection, days: int, today: date) -> str:
    rows = recent_events(conn, today - timedelta(days=days))
    if not rows:
        return f"No IPO events dated in the last {days} days."
    lines = [f"IPO events dated in the last {days} days (newest first)"]
    for r in rows:
        board = {"sme": "SME", "mainboard": "mainboard"}.get(r["board"], "")
        issue = f"issue #{r['issue_id']}" if r["issue_id"] else "pipeline"
        doc = r["link"].rsplit("/", 1)[-1] if r["link"] else ""
        lines.append(f"  {_day(r['event_date']):11s}  {EVENT_LABELS[r['event_type']]:38s} {r['display_name'][:40]:40s} "
                     f"{board:9s} {issue:10s} {doc}")
    return "\n".join(lines)


def issues_overview(conn: sqlite3.Connection) -> list[sqlite3.Row]:
    return conn.execute(
        f"""SELECT i.id, s.display_name, s.isin,
                   (SELECT MIN(event_date) FROM ipo_events WHERE issue_id = i.id) AS first_date,
                   (SELECT event_type FROM ipo_events WHERE issue_id = i.id
                    ORDER BY event_date DESC, id DESC LIMIT 1) AS last_event,
                   (SELECT MAX(event_date) FROM ipo_events WHERE issue_id = i.id) AS last_date,
                   {_ISSUE_BOARD.format(issue='i.id')} AS board,
                   (SELECT count(*) FROM ipo_subscription_snapshots WHERE issue_id = i.id) AS snapshots
            FROM ipo_issues i JOIN ipo_issuers s ON s.id = i.issuer_id
            ORDER BY last_date DESC, i.id DESC""").fetchall()


def format_issues(conn: sqlite3.Connection) -> str:
    rows = issues_overview(conn)
    if not rows:
        return "No IPO issues recorded yet."
    lines = ["IPO issues (use the # with `snapshot add --issue`)",
             f"  {'#':>4s}  {'company':40s} {'board':9s} {'ISIN':12s}  {'latest':44s} snapshots"]
    for r in rows:
        latest = f"{EVENT_LABELS.get(r['last_event'], '?')} {_day(r['last_date'])}"
        lines.append(f"  {r['id']:>4d}  {r['display_name'][:40]:40s} {r['board']:9s} {r['isin'] or '':12s}  "
                     f"{latest:44s} {r['snapshots']}")
    return "\n".join(lines)


def format_snapshots(conn: sqlite3.Connection, issue_id: int, cutoff: datetime) -> str:
    company = conn.execute("SELECT s.display_name FROM ipo_issues i JOIN ipo_issuers s ON s.id = i.issuer_id "
                           "WHERE i.id=?", (issue_id,)).fetchone()
    if company is None:
        return f"There is no issue #{issue_id}."
    snaps = effective_snapshots(conn, issue_id, cutoff)
    lines = [f"Subscription snapshots for issue #{issue_id} ({company[0]}) as known at {ist(cutoff)}"]
    if not snaps:
        lines.append("  none")
    for s in snaps:
        final = " FINAL" if s["is_final"] else ""
        corr = f" (corrects #{s['supersedes_snapshot_id']})" if s["supersedes_snapshot_id"] else ""
        lines.append(f"  #{s['id']}{final}{corr}: as of {ist(s['as_of'])}, recorded {ist(s['captured_at'])}, "
                     f"source: {s['source_ref']}")
        for cat, row in s["rows"].items():
            parts = [f"{row['times_subscribed']:g}x" if row["times_subscribed"] is not None else None,
                     f"offered {row['shares_offered']:,}" if row["shares_offered"] is not None else None,
                     f"bid {row['shares_bid']:,}" if row["shares_bid"] is not None else None,
                     f"{row['applications']:,} applications" if row["applications"] is not None else None]
            lines.append(f"      {cat:14s} " + ", ".join(p for p in parts if p))
    return "\n".join(lines)


def flag_details(conn: sqlite3.Connection, limit: int = 20) -> list[str]:
    out = []
    for r in conn.execute("SELECT * FROM ipo_quality_flags ORDER BY id DESC LIMIT ?", (limit,)):
        out.append(f"  {ist(r['flagged_at'])}  {r['flag']:26s} {json.dumps(json.loads(r['detail_json']), ensure_ascii=False)}")
    return out
