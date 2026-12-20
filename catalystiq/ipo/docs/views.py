"""Read-only views of the issue details found in stored documents: `details`, `upcoming`,
and the summary printed after a rules run. No writes here.

A detail is used only when it is verified and every verified fact for it agrees. When
documents disagree, every value is shown with its source and none is used. The arithmetic
checks below are plain sums and comparisons of the stated figures; they never change a value.
"""
from __future__ import annotations

import sqlite3
import textwrap
from collections import defaultdict
from datetime import date, datetime, timedelta
from decimal import Decimal

from catalystiq.ipo import config
from catalystiq.ipo.watcher.store import utc_iso

from .extract import EXTRACTOR, EXTRACTOR_VERSION, FIELDS, Detail, RunResult, current_facts, details_by_field
from .report import DOC_LABELS, ist_short, stored_text

# What `details` shows, in order: a label and the fields that make up the line.
ROWS = [
    ("Board", ("board",)),
    ("Price band", ("price_band_low", "price_band_high")),
    ("Offer price (final)", ("offer_price",)),
    ("Anchor offer price", ("anchor_offer_price",)),
    ("Face value", ("face_value",)),
    ("Minimum bid lot", ("min_bid_lot",)),
    ("Anchor bidding date", ("anchor_bid_date",)),
    ("Bids open", ("bid_open_date",)),
    ("Bids close", ("bid_close_date",)),
    ("Trading starts", ("listing_date",)),
    ("Offer size", ("offer_shares", "offer_amount")),
    ("Fresh issue", ("fresh_issue_shares", "fresh_issue_amount")),
    ("Offer for sale", ("ofs_shares", "ofs_amount")),
]
DATE_FIELDS = ("anchor_bid_date", "bid_open_date", "bid_close_date", "listing_date")


def ist_text(dt: datetime) -> str:
    return dt.astimezone(config.EXCHANGE_TZ).strftime("%d-%b-%Y %H:%M IST")


def indian_grouping(n: int) -> str:
    """12345678 -> '1,23,45,678' (lakh and crore grouping)."""
    sign, s = ("-", str(-n)) if n < 0 else ("", str(n))
    if len(s) <= 3:
        return sign + s
    head, tail = s[:-3], s[-3:]
    groups = []
    while len(head) > 2:
        groups.insert(0, head[-2:])
        head = head[:-2]
    return sign + ",".join(([head] if head else []) + groups + [tail])


def value_text(field: str, value: str) -> str:
    unit = FIELDS[field].unit
    if unit == "date":
        return date.fromisoformat(value).strftime("%a %d-%b-%Y")
    if unit == "inr_per_share":
        return f"₹{value}"
    if unit == "shares":
        n = Decimal(value)
        return f"{indian_grouping(int(n))} shares" if n == n.to_integral_value() else f"{value} shares"
    if unit == "inr":
        return f"₹{Decimal(value) / Decimal(10) ** 7:,.2f} crore"
    if unit == "board":
        return {"mainboard": "Main board"}.get(value, value)
    return value


def source_text(f: sqlite3.Row) -> str:
    label = f" (printed {f['page_label']})" if f["page_label"] and f["page_label"] != str(f["page_index"]) else ""
    return f"#{f['document_id']} p.{f['page_index']}{label}"


def _sources(details: list[Detail]) -> str:
    seen: list[str] = []
    for d in details:
        for f in d.facts:
            s = source_text(f)
            if f["check_status"] == "verified" and s not in seen:
                seen.append(s)
    return ", ".join(seen)


def row_data(label: str, fields: tuple[str, ...], by_field: dict[str, Detail]) -> dict:
    """One `details` row as data. state: none (not found), conflict (documents disagree, none used),
    unchecked (found but no quote passed the page check) or ok."""
    present = [by_field[f] for f in fields if f in by_field]
    row = {"label": label, "state": "none", "value": "", "sources": "", "missing": "", "conflicts": []}
    if not present:
        return row
    conflicts = [d for d in present if d.conflict]
    if conflicts:
        row["state"] = "conflict"
        for d in conflicts:
            for v in d.values:
                where = ", ".join(source_text(f) for f in d.facts if f["value"] == v and f["check_status"] == "verified")
                row["conflicts"].append({"label": FIELDS[d.field].label, "value": value_text(d.field, v),
                                         "sources": where})
        return row
    shown = [value_text(d.field, d.agreed) for d in present if d.agreed is not None]
    if not shown:
        row["state"] = "unchecked"
        return row
    joiner = " – " if fields[0] == "price_band_low" and len(shown) == 2 else " · "
    missing = [FIELDS[f].label for f in fields if f not in by_field or by_field[f].agreed is None]
    row.update(state="ok", value=joiner.join(shown), sources=_sources(present),
               missing="; ".join(missing) if missing and len(fields) > 1 else "")
    return row


def _row(label: str, fields: tuple[str, ...], by_field: dict[str, Detail]) -> list[str]:
    r = row_data(label, fields, by_field)
    if r["state"] == "none":
        return [f"  {label:22s} -  not found"]
    if r["state"] == "conflict":
        out = [f"  {label:22s} DOCUMENTS DISAGREE: not used"]
        for c in r["conflicts"]:
            out.append(f"  {'':22s}   {c['label']}: {c['value']}  ({c['sources']})")
        return out
    if r["state"] == "unchecked":
        return [f"  {label:22s} -  found, but its quote did not pass the page check (not used)"]
    tail = f"  ({r['missing']}: not found)" if r["missing"] else ""
    return [f"  {label:22s} {r['value']:38s} {r['sources']}{tail}"]


def agreed_values(by_field: dict[str, Detail]) -> dict[str, str]:
    return {f: d.agreed for f, d in by_field.items() if d.agreed is not None}


def arithmetic_results(values: dict[str, str]) -> list[tuple[bool, str, str]]:
    """Plain sums and comparisons of the stated figures: (passed, what was compared, extra detail)."""
    out = []
    n = {f: Decimal(v) for f, v in values.items() if FIELDS[f].unit in ("inr", "inr_per_share", "shares")}
    d = {f: date.fromisoformat(v) for f, v in values.items() if FIELDS[f].unit == "date"}
    for kind, unit_text in (("shares", "shares"), ("amount", "amount")):
        parts = [f"fresh_issue_{kind}", f"ofs_{kind}", f"offer_{kind}"]
        if all(p in n for p in parts):
            total = n[parts[0]] + n[parts[1]]
            ok = total == n[parts[2]]
            out.append((ok, f"fresh issue + offer for sale = offer size ({unit_text})",
                        "" if ok else f": {value_text(parts[2], str(total))} vs {value_text(parts[2], values[parts[2]])}"))
    if all(f in n for f in ("offer_price", "price_band_low", "price_band_high")):
        ok = n["price_band_low"] <= n["offer_price"] <= n["price_band_high"]
        out.append((ok, "the offer price is inside the price band", ""))
    order = [f for f in ("anchor_bid_date", "bid_open_date", "bid_close_date", "listing_date") if f in d]
    if len(order) >= 2:
        strict = {("anchor_bid_date", "bid_open_date"), ("bid_close_date", "listing_date"),
                  ("anchor_bid_date", "bid_close_date"), ("anchor_bid_date", "listing_date"),
                  ("bid_open_date", "listing_date")}
        ok = all((d[a] < d[b]) if (a, b) in strict else (d[a] <= d[b]) for a, b in zip(order, order[1:]))
        names = " < ".join(FIELDS[f].label.lower() for f in order).replace("< bids close", "<= bids close")
        out.append((ok, f"dates in order: {names}", ""))
    return out


def arithmetic_checks(values: dict[str, str]) -> list[str]:
    """Plain sums and comparisons of the stated figures. Each line starts 'ok' or 'DIFFERS'."""
    return [f"  {'ok' if ok else 'DIFFERS':8s}{what}{extra}" for ok, what, extra in arithmetic_results(values)]


def quote_groups(facts: list[sqlite3.Row]) -> list[dict]:
    """The quotes behind facts, one entry per (document, page, quote), in document and page order.
    `quote` is the stored text, unchanged."""
    groups: dict[tuple, list[sqlite3.Row]] = {}
    for f in facts:
        groups.setdefault((f["document_id"], f["page_index"], f["quote"]), []).append(f)
    out = []
    for (doc, page, quote), rows in sorted(groups.items(), key=lambda kv: (kv[0][0], kv[0][1])):
        out.append({"document_id": doc, "page": page, "source": source_text(rows[0]), "quote": quote,
                    "rules": ", ".join(dict.fromkeys(r["rule"] for r in rows)),
                    "fields": list(dict.fromkeys(r["field"] for r in rows)),
                    "unchecked": None if all(r["check_status"] == "verified" for r in rows) else rows[0]["check_detail"]})
    return out


def _quote_lines(facts: list[sqlite3.Row]) -> list[str]:
    out = []
    for g in quote_groups(facts):
        status = "" if g["unchecked"] is None else f"  NOT CHECKED: {g['unchecked']}"
        out.append(f"  {g['source']} [{g['rules']}]{status}")
        out.extend(textwrap.wrap(f"“{' '.join(g['quote'].split())}”", width=100, initial_indent="      ",
                                 subsequent_indent="       "))
    return out


def _runs_text(conn: sqlite3.Connection, document_id: int, at: datetime) -> str:
    runs = conn.execute(
        """SELECT x.* FROM ipo_extraction_runs x JOIN ipo_readings r ON r.id = x.reading_id
           WHERE x.document_id = ? AND x.ran_at <= ? AND x.id = (
             SELECT max(x2.id) FROM ipo_extraction_runs x2 JOIN ipo_readings r2 ON r2.id = x2.reading_id
             WHERE x2.document_id = x.document_id AND r2.file_id = r.file_id AND x2.ran_at <= ?)
           ORDER BY x.id""", (document_id, utc_iso(at), utc_iso(at))).fetchall()
    if not runs:
        return ""
    found = sum(r["details_found"] for r in runs)
    versions = ", ".join(f"v{v}" for v in sorted({r["extractor_version"] for r in runs}))
    return f"; rules {versions} read it {ist_short(runs[-1]['ran_at'])}: {found} details"


def _why_no_details(conn: sqlite3.Connection, issue_id: int, document_ids: list[int]) -> list[str]:
    """Plain reasons, from what is stored, why an issue has no details."""
    states: dict[str, list[int]] = defaultdict(list)
    for doc_id in document_ids:
        outcomes = {r[0] for r in conn.execute(
            """SELECT r.outcome FROM ipo_downloads dl JOIN ipo_files f ON f.id = dl.file_id OR f.id IN (
                 SELECT z.file_id FROM ipo_zip_members z WHERE z.zip_file_id = dl.file_id AND z.outcome = 'stored')
               JOIN ipo_readings r ON r.file_id = f.id
               WHERE dl.document_id = ? AND dl.status = 'ok'""", (doc_id,))}
        stored = conn.execute("SELECT 1 FROM ipo_downloads WHERE document_id = ? AND status = 'ok'",
                              (doc_id,)).fetchone() is not None
        state = ("text" if "text" in outcomes else "no_text" if "no_text" in outcomes else
                 "unreadable" if outcomes else "stored_unread" if stored else "not_stored")
        states[state].append(doc_id)
    ids = {k: ", ".join(f"#{i}" for i in v) for k, v in states.items()}
    out = ["No details yet."]
    if "text" in ids:
        out.append(f"  {ids['text']}: has text but was not read by these rules yet. Run: "
                   f"python3 -m catalystiq.ipo docs extract --issue {issue_id}")
    if "no_text" in ids:
        out.append(f"  {ids['no_text']}: no text layer (probably a scan). The rules need text; reading scans (OCR) "
                   "is not part of this step.")
    if "unreadable" in ids:
        out.append(f"  {ids['unreadable']}: stored, but its PDF could not be read (see `docs list`).")
    if "stored_unread" in ids:
        out.append(f"  {ids['stored_unread']}: stored, but its pages have not been read yet.")
    if "not_stored" in ids:
        out.append(f"  {ids['not_stored']}: not downloaded. Documents are downloaded only when you ask: "
                   "python3 -m catalystiq.ipo docs fetch --document ID")
    if not document_ids:
        out.append("  No documents are registered for this issue.")
    return out


why_no_details = _why_no_details


def format_details(conn: sqlite3.Connection, issue_id: int, at: datetime, *, asked_at: bool = False) -> str | None:
    """The `details --issue N` view, as known at `at`. None when there is no such issue."""
    issue = conn.execute("""SELECT i.id, s.display_name FROM ipo_issues i JOIN ipo_issuers s ON s.id = i.issuer_id
                            WHERE i.id = ?""", (issue_id,)).fetchone()
    if issue is None:
        return None
    when = f"as known at {ist_text(at)}" if asked_at else f"now ({ist_text(at)})"
    lines = [f"{issue['display_name']}: issue #{issue_id}, {when}",
             f"Details read from stored documents by fixed rules ({EXTRACTOR} v{EXTRACTOR_VERSION}). Only details whose",
             "quote passed the page check are used; p. is the page number in the PDF.", "",
             "Documents (their current state)"]
    docs = conn.execute("SELECT * FROM ipo_documents WHERE issue_id = ? ORDER BY id", (issue_id,)).fetchall()
    for d in docs:
        lines.append(f"  #{d['id']:<4d}{DOC_LABELS.get(d['doc_type'], d['doc_type'])[:26]:26s} "
                     f"{stored_text(conn, d['id'])}{_runs_text(conn, d['id'], at)}")
    if not docs:
        lines.append("  none registered")
    facts = list(current_facts(conn, issue_id, at))
    lines.append("")
    if not facts:
        if asked_at:
            lines.append("No details were known at that time.")
        else:
            lines.extend(_why_no_details(conn, issue_id, [d["id"] for d in docs]))
        return "\n".join(lines)
    by_field = details_by_field(facts)
    lines.append("Details")
    for label, fields in ROWS:
        lines.extend(_row(label, fields, by_field))
    checks = arithmetic_checks(agreed_values(by_field))
    if checks:
        lines += ["", "Checks (plain arithmetic on the details above; nothing is changed)"] + checks
    lines += ["", "Quotes (each page's own words)"] + _quote_lines(facts)
    return "\n".join(lines)


def upcoming_data(conn: sqlite3.Connection, now: datetime, days: int) -> dict:
    """Issues whose checked dates fall in the next `days` days, or whose bidding is open today.

    {today, end, shown: [{issue_id, name, open_now, dates, values}], disagree: [(issue_id, name)], not_shown}
    `shown` is in date order; dates and values are the agreed ones only."""
    today = now.astimezone(config.EXCHANGE_TZ).date()
    end = today + timedelta(days=days)
    by_issue: dict[int, list[sqlite3.Row]] = defaultdict(list)
    for f in current_facts(conn, None, now):
        if f["issue_id"] is not None:
            by_issue[f["issue_id"]].append(f)
    names = {r["id"]: r["display_name"] for r in conn.execute(
        "SELECT i.id, s.display_name FROM ipo_issues i JOIN ipo_issuers s ON s.id = i.issuer_id")}
    shown, disagree = [], []
    for issue_id, facts in sorted(by_issue.items()):
        by_field = details_by_field(facts)
        if any(by_field[f].conflict for f in DATE_FIELDS if f in by_field):
            disagree.append((issue_id, names.get(issue_id, "?")))
            continue
        values = agreed_values(by_field)
        dates = {f: date.fromisoformat(values[f]) for f in DATE_FIELDS if f in values}
        opens, closes = dates.get("bid_open_date"), dates.get("bid_close_date")
        open_now = opens is not None and closes is not None and opens <= today <= closes
        if open_now or any(today <= d <= end for d in dates.values()):
            shown.append((min([d for d in dates.values() if d >= today] or [today]), issue_id, dates, values, open_now))
    return {"today": today, "end": end, "disagree": disagree, "not_shown": len(names) - len(by_issue),
            "shown": [{"issue_id": issue_id, "name": names.get(issue_id, "?"), "open_now": open_now,
                       "dates": dates, "values": values}
                      for _, issue_id, dates, values, open_now in sorted(shown, key=lambda t: t[:2])]}


def format_upcoming(conn: sqlite3.Connection, now: datetime, days: int) -> str:
    """Issues whose checked dates fall in the next `days` days, or whose bidding is open today."""
    data = upcoming_data(conn, now, days)
    lines = [f"IPO dates from {data['today']:%a %d-%b-%Y} to {data['end']:%a %d-%b-%Y}, from checked document details only"]
    if not data["shown"]:
        lines.append("  none found")
    for item in data["shown"]:
        dates, values = item["dates"], item["values"]
        parts = [f"{FIELDS[f].label.lower()} {dates[f]:%a %d-%b}" for f in DATE_FIELDS if f in dates]
        extra = []
        if "price_band_low" in values and "price_band_high" in values:
            extra.append(f"price band ₹{values['price_band_low']}–₹{values['price_band_high']}")
        if "min_bid_lot" in values:
            extra.append(f"lot {values['min_bid_lot']} shares")
        lines.append(f"  #{item['issue_id']:<4d}{item['name']}{'  (bidding open today)' if item['open_now'] else ''}")
        lines.append(f"        {' · '.join(parts)}" + (f"  ({', '.join(extra)})" if extra else ""))
    if data["disagree"]:
        lines.append("Not used because documents disagree on a date: "
                     + ", ".join(f"#{i} {name}" for i, name in data["disagree"]) + " (see `details --issue N`)")
    if data["not_shown"]:
        lines.append(f"Not shown: {data['not_shown']} issue(s) with no details read from a stored document. Dates in feed "
                     f"items are not used here.")
    return "\n".join(lines)


def format_runs(conn: sqlite3.Connection, runs: list[RunResult]) -> str:
    if not runs:
        return f"Details: nothing new to read (every stored document with text was already read by rules v{EXTRACTOR_VERSION})."
    lines = [f"Details read by rules v{EXTRACTOR_VERSION}"]
    for r in runs:
        d = conn.execute("""SELECT d.doc_type, d.issue_id, s.display_name FROM ipo_documents d
                            JOIN ipo_issuers s ON s.id = d.issuer_id WHERE d.id = ?""", (r.document_id,)).fetchone()
        unchecked = f", {r.unverified} NOT CHECKED" if r.unverified else ""
        issue = f"issue #{d['issue_id']}" if d["issue_id"] else "no issue yet"
        lines.append(f"  #{r.document_id} {d['display_name'][:40]} ({DOC_LABELS.get(d['doc_type'], d['doc_type'])}, "
                     f"{issue}): {r.details_found} details{unchecked}")
    lines.append("See them with: python3 -m catalystiq.ipo details --issue N")
    return "\n".join(lines)
