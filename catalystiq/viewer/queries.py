"""Read-only queries behind the viewer.

Every function takes an open connection and returns plain lists/dicts, so the logic is
testable without Streamlit. Nothing here writes: `open_readonly()` opens SQLite with
`mode=ro`, so even a bug cannot change the database.

Time rules used on the screens:
* "today" is the current calendar day in India (IST).
* Desk counts and charts use NSE's own timestamp, except for feeds whose timestamp marks a
  feed rebuild rather than a publication (Corporate_action, recorded in `feed_policies`).
  Those timestamps are never treated as publication times.
* Presentation labels (feed names, corporate-action kinds) are derived from NSE's text by the
  fixed rules below; the verbatim text is always shown next to them.
"""
from __future__ import annotations

import json
import sqlite3
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

IST = ZoneInfo("Asia/Kolkata")
REQUIRED_SCHEMA = 3

# Mutual-fund NAV notices: routine, very frequent, not company catalysts. Hidden by default, always counted.
ROUTINE_CATEGORIES = ("Declaration of NAV",)

# Corporate-action kinds, matched as words in NSE's PURPOSE text (verbatim text is always shown too).
ACTION_KINDS = ("Dividend", "Split", "Bonus", "Buyback", "Rights")
_KIND_WORDS = {
    "Dividend": ("DIVIDEND",),
    "Split": ("SPLIT", "SUB-DIVISION", "SUBDIVISION"),
    "Bonus": ("BONUS",),
    "Buyback": ("BUY BACK", "BUYBACK", "BUY-BACK"),
    "Rights": ("RIGHTS",),
}

# Quality flags shown to people (the rest are internal bookkeeping).
FLAG_LABELS = {
    "historical_content_duplicate": "Historical copy",
    "ts_future_dated": "NSE time later than first seen",
    "content_repeat_new_pubdate": "Repeated with a new NSE time",
    "identity_algorithm2_ineligible": "Exact-match identity only",
    "ts_filename_12h_discrepancy": "12-hour time mismatch in link",
    "ts_midnight_exact": "NSE time exactly midnight",
    "ts_missing": "No NSE time",
    "ts_unparseable": "Unreadable NSE time",
    "title_missing": "No title",
    "description_missing": "No description",
}
QUIET_FLAGS = ("last_seen_lower_bound", "title_has_suffix", "link_missing")


class ViewerError(Exception):
    """The database cannot be shown (missing, or not at the schema the viewer needs)."""


def open_readonly(path: str | Path) -> sqlite3.Connection:
    p = Path(path)
    if not p.exists():
        raise ViewerError(f"database not found: {p}")
    conn = sqlite3.connect(p.resolve().as_uri() + "?mode=ro", uri=True, check_same_thread=False)
    conn.row_factory = sqlite3.Row
    version = conn.execute("PRAGMA user_version").fetchone()[0]
    if version < REQUIRED_SCHEMA:
        conn.close()
        raise ViewerError(f"database is at schema v{version}; the viewer needs v{REQUIRED_SCHEMA} "
                          f"(run `python -m catalystiq.database migrate`)")
    return conn


# ---------------------------------------------------------------- time helpers
def now_ist() -> datetime:
    return datetime.now(IST)


def start_of_day(now: datetime) -> datetime:
    return now.astimezone(IST).replace(hour=0, minute=0, second=0, microsecond=0)


def to_ist(ts: str | None) -> datetime | None:
    """ISO timestamp with an offset -> aware IST datetime; None if missing, invalid or naive."""
    if not ts:
        return None
    try:
        dt = datetime.fromisoformat(ts)
    except ValueError:
        return None
    return dt.astimezone(IST) if dt.tzinfo else None


def parse_nse_date(text: str | None) -> date | None:
    """'23-Dec-2026' -> date(2026, 12, 23); None for '-', blanks or anything else."""
    if not text:
        return None
    try:
        return datetime.strptime(text.strip(), "%d-%b-%Y").date()
    except ValueError:
        return None


def ist(ts: str | None) -> str:
    """'2026-12-12T11:23:02.1+00:00' -> '12-Dec-2026 16:53:02 IST' (blank if missing)."""
    dt = to_ist(ts)
    if dt is None:
        return ts or ""
    return dt.strftime("%d-%b-%Y %H:%M:%S IST")


def _utc(dt: datetime) -> str:
    return dt.astimezone(timezone.utc).isoformat(timespec="microseconds")


def _rows(conn, sql, params=()) -> list[dict]:
    return [dict(r) for r in conn.execute(sql, params)]


def attr(pairs: list, key: str) -> str | None:
    for k, v in pairs:
        if k and k.upper() == key.upper():
            return v
    return None


def free_text(pairs: list) -> str | None:
    """The unlabelled sentence NSE puts before the labelled fields (e.g. '... has informed the Exchange ...')."""
    for k, v in pairs:
        if k is None and v:
            return v
    return None


def _feed_generation_feeds(conn) -> set[str]:
    return {r[0] for r in conn.execute(
        "SELECT feed_name FROM feed_policies WHERE pubdate_semantics='feed_generation' AND superseded_at IS NULL")}


def _historical_owners(conn) -> dict[int, int]:
    return {r[0]: r[1] for r in conn.execute(
        "SELECT announcement_id, json_extract(detail_json, '$.owner_announcement_id') FROM announcement_quality_flags "
        "WHERE flag='historical_content_duplicate'")}


# ---------------------------------------------------------------- overview / health
def summary(conn) -> dict:
    q = lambda sql, *p: conn.execute(sql, p).fetchone()[0]   # noqa: E731
    return {
        "announcements": q("SELECT count(*) FROM announcements"),
        "feeds": q("SELECT count(DISTINCT source_feed) FROM announcements"),
        "corporate_actions": q("SELECT count(*) FROM announcements WHERE source_feed='Corporate_action'"),
        "historical_copies": q("SELECT count(*) FROM announcement_quality_flags "
                               "WHERE flag='historical_content_duplicate'"),
        "variants": q("SELECT count(*) FROM announcement_variants"),
        "last_fetch_at": q("SELECT max(fetched_at) FROM fetch_log"),
        "first_fetch_at": q("SELECT min(fetched_at) FROM fetch_log"),
        "fetches": q("SELECT count(*) FROM fetch_log"),
        "fetch_errors": q("SELECT count(*) FROM fetch_log WHERE status='error'"),
        "schema": q("PRAGMA user_version"),
    }


def feed_health(conn) -> list[dict]:
    """Latest fetch per feed, plus totals."""
    return _rows(conn, """
        SELECT f.feed_name, f.fetched_at, f.status, f.http_status, f.items_seen, f.items_new,
               f.items_new_variants, f.feed_built_at, f.newest_item_at, f.error, f.error_kind,
               (SELECT count(*) FROM fetch_log x WHERE x.feed_name=f.feed_name) AS fetches,
               (SELECT count(*) FROM fetch_log x WHERE x.feed_name=f.feed_name AND x.status='error') AS errors,
               (SELECT count(*) FROM announcements a WHERE a.source_feed=f.feed_name) AS stored
        FROM fetch_log f
        WHERE f.id = (SELECT max(id) FROM fetch_log x WHERE x.feed_name=f.feed_name)
        ORDER BY f.feed_name""")


def collection_gaps(conn, min_gap: timedelta = timedelta(hours=1)) -> list[dict]:
    """Periods longer than `min_gap` with no collector run at all (items published then may be missing)."""
    times = [datetime.fromisoformat(r[0]) for r in conn.execute(
        "SELECT DISTINCT fetched_at FROM fetch_log ORDER BY fetched_at")]
    gaps = []
    for a, b in zip(times, times[1:]):
        if b - a >= min_gap:
            gaps.append({"from": a.isoformat(), "to": b.isoformat(), "hours": round((b - a).total_seconds() / 3600, 1)})
    return gaps


def collection_days(conn, now: datetime | None = None, days: int = 30) -> list[dict]:
    """One entry per IST day (oldest first): how many times the collector ran that day.

    A run fetches every feed once, so a day's runs = the most fetches any single feed had that day.
    """
    today = (now or now_ist()).astimezone(IST).date()
    per_feed: dict[tuple[date, str], int] = {}
    for feed, ts in conn.execute("SELECT feed_name, fetched_at FROM fetch_log"):
        dt = to_ist(ts)
        if dt is not None:
            per_feed[(dt.date(), feed)] = per_feed.get((dt.date(), feed), 0) + 1
    per_day: dict[date, int] = {}
    for (day, _), n in per_feed.items():
        per_day[day] = max(per_day.get(day, 0), n)
    return [{"day": today - timedelta(days=i), "runs": per_day.get(today - timedelta(days=i), 0)}
            for i in range(days - 1, -1, -1)]


def fetch_log(conn, limit: int = 200) -> list[dict]:
    return _rows(conn, "SELECT id, fetched_at, feed_name, status, http_status, items_seen, items_new, "
                       "items_new_variants, items_rejected, feed_built_at, duration_ms, error_kind, error "
                       "FROM fetch_log ORDER BY id DESC LIMIT ?", (limit,))


# ---------------------------------------------------------------- filings
def feeds(conn) -> list[str]:
    return [r[0] for r in conn.execute("SELECT DISTINCT source_feed FROM announcements ORDER BY 1")]


def categories(conn) -> list[str]:
    return [r[0] for r in conn.execute(
        "SELECT DISTINCT category FROM announcements WHERE category IS NOT NULL AND category != '' ORDER BY 1")]


def _filters(feeds=None, search=None, category=None, seen_since=None, since=None,
             hide_routine=False, exclude_feeds=()) -> tuple[str, list]:
    where, params = [], []
    if feeds:
        where.append(f"a.source_feed IN ({','.join('?' * len(feeds))})")
        params += list(feeds)
    if exclude_feeds:
        where.append(f"a.source_feed NOT IN ({','.join('?' * len(exclude_feeds))})")
        params += list(exclude_feeds)
    if search:
        where.append("(a.title_raw LIKE ? OR a.description LIKE ? OR a.company_name_clean LIKE ?)")
        params += [f"%{search}%"] * 3
    if category:
        where.append("a.category = ?")
        params.append(category)
    if seen_since:
        where.append("a.first_seen_at >= ?")
        params.append(_utc(seen_since))
    if since:      # NSE's time where known, else when we first saw it (julianday normalises the offsets)
        where.append("julianday(COALESCE(a.published_at, a.first_seen_at)) >= julianday(?)")
        params.append(since.isoformat())
    if hide_routine:
        where.append(f"COALESCE(a.category, '') NOT IN ({','.join('?' * len(ROUTINE_CATEGORIES))})")
        params += list(ROUTINE_CATEGORIES)
    return (("WHERE " + " AND ".join(where)) if where else ""), params


def announcements(conn, *, feeds: list[str] | None = None, search: str | None = None,
                  category: str | None = None, seen_since: datetime | None = None,
                  since: datetime | None = None, hide_routine: bool = False,
                  exclude_feeds: tuple[str, ...] = (), limit: int = 1000) -> list[dict]:
    where, params = _filters(feeds, search, category, seen_since, since, hide_routine, exclude_feeds)
    sql = f"""
        SELECT a.id, a.first_seen_at, a.last_seen_at, a.source_feed, a.company_name_clean, a.title_raw,
               a.category, a.published_at_raw, a.published_at, a.link, a.description, a.attributes_json,
               a.dedup_version,
               (SELECT count(*) FROM announcement_variants v WHERE v.announcement_id=a.id) AS forms_seen,
               (SELECT count(*) FROM announcement_sources s WHERE s.announcement_id=a.id) AS feeds_seen_in,
               (SELECT group_concat(flag, ', ') FROM announcement_quality_flags f
                 WHERE f.announcement_id=a.id AND f.flag NOT IN ({','.join('?' * len(QUIET_FLAGS))})) AS flags
        FROM announcements a {where}
        ORDER BY julianday(COALESCE(a.published_at, a.first_seen_at)) DESC, a.id DESC LIMIT ?"""
    return _rows(conn, sql, list(QUIET_FLAGS) + params + [limit])


def count_announcements(conn, **filters) -> int:
    where, params = _filters(**filters)
    return conn.execute(f"SELECT count(*) FROM announcements a {where}", params).fetchone()[0]


def latest_filings(conn, limit: int = 12) -> list[dict]:
    """Newest company filings: routine NAV notices and feed-rebuild-timestamp feeds left out."""
    return announcements(conn, hide_routine=True, exclude_feeds=tuple(sorted(_feed_generation_feeds(conn))),
                         limit=limit)


def _published_today(conn, now: datetime) -> list[dict]:
    """Filings whose NSE timestamp falls today (IST), from feeds where that timestamp is a publication time."""
    today, skip = now.astimezone(IST).date(), _feed_generation_feeds(conn)
    out = []
    for r in conn.execute("SELECT id, source_feed, category, published_at FROM announcements "
                          "WHERE published_at >= ?", ((now - timedelta(days=2)).date().isoformat(),)):
        dt = to_ist(r["published_at"])
        if dt is not None and dt.date() == today and r["source_feed"] not in skip:
            out.append({"id": r["id"], "feed": r["source_feed"], "category": r["category"] or "", "at": dt})
    return out


def desk_numbers(conn, now: datetime | None = None) -> dict:
    rows = _published_today(conn, now or now_ist())
    routine = sum(r["category"] in ROUTINE_CATEGORIES for r in rows)
    return {"company_today": len(rows) - routine, "routine_today": routine}


def hourly_counts(conn, now: datetime | None = None) -> list[dict]:
    """Company filings per IST hour today (24 rows, zeros included), by NSE timestamp."""
    counts = [0] * 24
    for r in _published_today(conn, now or now_ist()):
        if r["category"] not in ROUTINE_CATEGORIES:
            counts[r["at"].hour] += 1
    return [{"hour": h, "window": f"{h:02d}:00–{(h + 1) % 24:02d}:00", "filings": n} for h, n in enumerate(counts)]


def last_filing_day(conn, before: datetime | None = None) -> date | None:
    """The most recent IST day before `before`'s day that has a company filing (by NSE time), or None.
    Fund NAV notices and feeds whose timestamp is a rebuild time are left out, as on the Today page."""
    skip = sorted(_feed_generation_feeds(conn))
    marks = ",".join("?" * len(skip)) or "''"
    routine = ",".join("?" * len(ROUTINE_CATEGORIES))
    row = conn.execute(
        "SELECT published_at FROM announcements WHERE published_at IS NOT NULL "
        "AND julianday(published_at) < julianday(?) "
        f"AND source_feed NOT IN ({marks}) AND COALESCE(category, '') NOT IN ({routine}) "
        "ORDER BY julianday(published_at) DESC LIMIT 1",
        (start_of_day(before or now_ist()).isoformat(), *skip, *ROUTINE_CATEGORIES)).fetchone()
    dt = to_ist(row["published_at"]) if row else None
    return dt.date() if dt else None


FEED_SUBJECT = {"Board_Meetings": "Board meeting intimation", "Financial_Results": "Financial results"}


def subject_counts(conn, now: datetime | None = None, top: int = 8) -> tuple[list[dict], int, int]:
    """Today's company filings by subject: (top rows, other subjects, filings in other subjects)."""
    tally: dict[str, int] = {}
    for r in _published_today(conn, now or now_ist()):
        if r["category"] in ROUTINE_CATEGORIES:
            continue
        subject = r["category"] or FEED_SUBJECT.get(r["feed"], "No subject given")
        tally[subject] = tally.get(subject, 0) + 1
    ranked = sorted(tally.items(), key=lambda kv: (-kv[1], kv[0]))
    rest = ranked[top:]
    return ([{"subject": s, "filings": n} for s, n in ranked[:top]], len(rest), sum(n for _, n in rest))


def upcoming(conn, now: datetime | None = None, days: int = 30) -> list[dict]:
    """Board meetings and ex-dates from today to `days` ahead, soonest first (dates exactly as NSE gives them)."""
    today = (now or now_ist()).astimezone(IST).date()
    horizon = today + timedelta(days=days)
    events = []
    for r in conn.execute("SELECT id, company_name_clean, title_raw, attributes_json FROM announcements "
                          "WHERE source_feed='Board_Meetings'"):
        attrs = json.loads(r["attributes_json"] or "[]")
        d = parse_nse_date(attr(attrs, "Meeting Date"))
        if d and today <= d <= horizon:
            events.append({"date": d, "type": "Board meeting", "company": r["company_name_clean"] or r["title_raw"],
                           "detail": free_text(attrs) or "", "id": r["id"], "kinds": []})
    for a in corporate_actions(conn):
        d = a["ex_date_parsed"]
        if a["status"] == "event record" and d and today <= d <= horizon:
            events.append({"date": d, "type": "Ex-date", "company": a["company"], "detail": a["purpose"] or "",
                           "id": a["id"], "kinds": a["kinds"]})
    events.sort(key=lambda e: (e["date"], e["type"], e["company"] or "", e["id"]))
    return events


# ---------------------------------------------------------------- detail
def announcement_detail(conn, ann_id: int) -> dict | None:
    row = conn.execute("SELECT * FROM announcements WHERE id=?", (ann_id,)).fetchone()
    if row is None:
        return None
    a = dict(row)
    policy = conn.execute("SELECT pubdate_semantics, semantics_basis, evidence FROM feed_policies "
                          "WHERE feed_name=? AND superseded_at IS NULL", (a["source_feed"],)).fetchone()
    flags = _rows(conn, "SELECT flag, severity, detail_json, detected_at FROM announcement_quality_flags "
                        "WHERE announcement_id=? ORDER BY id", (ann_id,))
    for f in flags:
        f["detail"] = json.loads(f.pop("detail_json")) if f.get("detail_json") else None
        f["label"] = FLAG_LABELS.get(f["flag"])
    dup = next((f["detail"] for f in flags if f["flag"] == "historical_content_duplicate"), None)
    attributes = json.loads(a["attributes_json"] or "[]")
    return {
        "announcement": a,
        "attributes": attributes,
        "title_attributes": json.loads(a["title_attributes_json"] or "[]"),
        "summary_text": free_text(attributes),
        "pubdate_semantics": dict(policy) if policy else
            {"pubdate_semantics": "unknown", "semantics_basis": "assumed", "evidence": "no recorded policy for this feed"},
        "sources": _rows(conn, "SELECT feed_name, first_seen_at, last_seen_at, first_seen_fetch_id, last_seen_fetch_id "
                               "FROM announcement_sources WHERE announcement_id=? ORDER BY first_seen_at", (ann_id,)),
        "variants": _rows(conn, "SELECT id, feed_name, published_at_raw, pubdate_semantics, first_seen_at, last_seen_at, "
                                "first_seen_fetch_id, last_seen_fetch_id, raw_item FROM announcement_variants "
                                "WHERE announcement_id=? ORDER BY id", (ann_id,)),
        "flags": flags,
        "identity_keys": _rows(conn, "SELECT namespace, key, registered_by, registered_at FROM "
                                     "announcement_identity_keys WHERE announcement_id=? ORDER BY namespace, registered_at",
                               (ann_id,)),
        "historical_copy_of": dup["owner_announcement_id"] if dup else None,
        "historical_copies": [r[0] for r in conn.execute(
            "SELECT announcement_id FROM announcement_quality_flags WHERE flag='historical_content_duplicate' "
            "AND json_extract(detail_json, '$.owner_announcement_id') = ? ORDER BY 1", (ann_id,))],
    }


# ---------------------------------------------------------------- corporate actions
def action_kinds(purpose: str | None) -> list[str]:
    """Kinds named in NSE's PURPOSE text, in fixed order; ['Other'] when none is named."""
    text = (purpose or "").upper()
    kinds = [k for k in ACTION_KINDS if any(w in text for w in _KIND_WORDS[k])]
    return kinds or ["Other"]


def corporate_actions(conn) -> list[dict]:
    """Corporate_action announcements with the fields NSE states, shown verbatim (nothing interpreted)."""
    owners = _historical_owners(conn)
    out = []
    for r in conn.execute(
            "SELECT a.id, a.company_name_clean, a.title_raw, a.attributes_json, a.title_attributes_json, "
            "a.first_seen_at, a.last_seen_at, "
            "EXISTS (SELECT 1 FROM announcement_identity_keys k WHERE k.announcement_id=a.id "
            "AND k.namespace='corporate_action_content_v2') AS has_v2, "
            "(SELECT count(*) FROM announcement_variants v WHERE v.announcement_id=a.id) AS forms_seen, "
            "(SELECT group_concat(published_at_raw, ' | ') FROM announcement_variants v WHERE v.announcement_id=a.id) "
            "AS timestamps_seen FROM announcements a WHERE a.source_feed='Corporate_action' "
            "ORDER BY a.first_seen_at DESC, a.id DESC"):
        attrs = json.loads(r["attributes_json"] or "[]")
        title_attrs = json.loads(r["title_attributes_json"] or "[]")
        purpose = attr(attrs, "PURPOSE")
        ex_date = attr(title_attrs, "EX-DATE")
        out.append({
            "id": r["id"], "company": r["company_name_clean"] or r["title_raw"],
            "purpose": purpose, "kinds": action_kinds(purpose),
            "ex_date": ex_date, "ex_date_parsed": parse_nse_date(ex_date),
            "record_date": attr(attrs, "RECORD DATE"), "face_value": attr(attrs, "FACE VALUE"),
            "series": attr(attrs, "SERIES"),
            "status": (f"historical copy of #{owners[r['id']]}" if r["id"] in owners else "event record"),
            "copy_of": owners.get(r["id"]),
            "forms_seen": r["forms_seen"], "timestamps_seen": r["timestamps_seen"],
            "first_seen_at": r["first_seen_at"], "last_seen_at": r["last_seen_at"],
            "identity": "content key (algorithm 2)" if r["has_v2"] else "exact item only (algorithm 1)",
        })
    return out
