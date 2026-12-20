"""Feed freshness monitoring for the IPO watcher (phase I1b). Read-only: it never writes.

`python3 -m catalystiq.ipo health` gives each feed a one-word verdict:

  healthy      the latest fetch worked and NSE had rebuilt the feed recently
  delayed      the latest fetch worked, but NSE hadn't rebuilt the feed for 30+ minutes
  retrying     the latest fetch failed (fewer than 3 in a row); the next run tries again
  failing      the last 3 or more fetches failed
  paused       NSE refused the feed 3 times in a row; requests pause (see watcher/cooldown.py)
  not running  no fetch for 45+ minutes: the schedule is off, the Mac slept, or runs are skipped

For Circulars it also reports the pre-midnight capture: a good fetch between 23:30 and
23:59 IST on each recent day, so the day's list was stored before NSE started a new one.

Exit codes follow the usual monitoring convention, so a later alert step can use them
unchanged:
  0  healthy
  1  warning: delayed, retrying or not running, or yesterday's pre-midnight capture was missed
  2  failing: failing or paused (a paused feed collects nothing for hours)
"""
from __future__ import annotations

import sqlite3
from collections import Counter
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta

from catalystiq.ipo import config
from catalystiq.ipo.report import ist
from catalystiq.ipo.watcher.cooldown import Cooldown, cooldown
from catalystiq.ipo.watcher.store import IpoRepository, from_utc_iso, utc_iso

NOT_RUNNING_AFTER = timedelta(minutes=45)       # three missed 15-minute runs
FAILING_AFTER = 3                               # failed fetches in a row
DAILY_FEED = "Circulars"
PRE_MIDNIGHT_START = time(23, 30)               # IST; the scheduled 23:55 run falls inside
PRE_MIDNIGHT_DAYS = 7

HEALTHY, DELAYED, RETRYING, FAILING, PAUSED, NOT_RUNNING = (
    "healthy", "delayed", "retrying", "failing", "paused", "not running")
LEVEL = {HEALTHY: 0, DELAYED: 1, RETRYING: 1, NOT_RUNNING: 1, PAUSED: 2, FAILING: 2}
OVERALL = {0: "healthy", 1: "warning", 2: "failing"}


@dataclass(frozen=True)
class FeedHealth:
    feed: str
    verdict: str
    last_attempt: sqlite3.Row | None
    last_good: sqlite3.Row | None
    failures_in_a_row: int
    last_24h: dict[str, int]
    pause: Cooldown | None


def _ago(delta: timedelta) -> str:
    minutes = int(delta.total_seconds() // 60)
    if minutes < 1:
        return "just now"
    if minutes < 60:
        return f"{minutes} min ago"
    hours, minutes = divmod(minutes, 60)
    if hours < 48:
        return f"{hours} h {minutes} min ago" if minutes else f"{hours} h ago"
    return f"{hours // 24} days ago"


def feed_health(conn: sqlite3.Connection, feed: str, now: datetime) -> FeedHealth:
    rows = IpoRepository(conn).recent_fetches(feed)
    last_attempt = rows[0] if rows else None
    last_good = next((r for r in rows if r["status"] in ("ok", "stale")), None)
    failures = 0
    for row in rows:
        if row["status"] != "error":
            break
        failures += 1
    pause = cooldown(rows, now)
    counts = Counter({"ok": 0, "stale": 0, "error": 0})
    counts.update(dict(conn.execute(
        "SELECT status, count(*) FROM ipo_fetch_log WHERE feed=? AND status <> 'running' AND started_at >= ? "
        "GROUP BY status", (feed, utc_iso(now - timedelta(hours=24)))).fetchall()))

    if pause is not None:
        verdict = PAUSED
    elif failures >= FAILING_AFTER:
        verdict = FAILING
    elif last_attempt is None or now - from_utc_iso(last_attempt["started_at"]) > NOT_RUNNING_AFTER:
        verdict = NOT_RUNNING
    elif last_attempt["status"] == "error":
        verdict = RETRYING
    elif last_attempt["status"] == "stale":
        verdict = DELAYED
    else:
        verdict = HEALTHY
    return FeedHealth(feed, verdict, last_attempt, last_good, failures, dict(counts), pause)


def pre_midnight_captures(conn: sqlite3.Connection, now: datetime,
                          days: int = PRE_MIDNIGHT_DAYS) -> list[tuple[date, bool]]:
    """(day, captured?) for completed IST days since Circulars was first fetched, oldest first."""
    first = conn.execute("SELECT MIN(started_at) FROM ipo_fetch_log WHERE feed=? AND status IN ('ok','stale')",
                         (DAILY_FEED,)).fetchone()[0]
    if first is None:
        return []
    first_day = from_utc_iso(first).astimezone(config.EXCHANGE_TZ).date()
    today = now.astimezone(config.EXCHANGE_TZ).date()
    out = []
    for back in range(days, 0, -1):
        day = today - timedelta(days=back)
        if day < first_day:
            continue
        start = datetime.combine(day, PRE_MIDNIGHT_START, tzinfo=config.EXCHANGE_TZ)
        end = datetime.combine(day + timedelta(days=1), time(0, 0), tzinfo=config.EXCHANGE_TZ)
        hit = conn.execute("SELECT 1 FROM ipo_fetch_log WHERE feed=? AND status IN ('ok','stale') "
                           "AND started_at >= ? AND started_at < ? LIMIT 1",
                           (DAILY_FEED, utc_iso(start), utc_iso(end))).fetchone()
        out.append((day, hit is not None))
    return out


def evaluate(conn: sqlite3.Connection, now: datetime) -> tuple[list[FeedHealth], list[tuple[date, bool]], int]:
    feeds = [feed_health(conn, feed, now) for feed in config.IPO_FEEDS]
    captures = pre_midnight_captures(conn, now)
    level = max(LEVEL[f.verdict] for f in feeds)
    yesterday = now.astimezone(config.EXCHANGE_TZ).date() - timedelta(days=1)
    if any(day == yesterday and not captured for day, captured in captures):
        level = max(level, 1)            # some of yesterday's late circulars may be missing
    return feeds, captures, level


def _detail(h: FeedHealth, now: datetime) -> str:
    parts = []
    if h.pause is not None:
        parts.append(f"no requests until {ist(h.pause.until)} ({h.pause.refusals} refusals in a row)")
    if h.last_attempt is None:
        parts.append("never fetched")
    else:
        parts.append(f"last fetch {_ago(now - from_utc_iso(h.last_attempt['started_at']))} "
                     f"({h.last_attempt['status']})")
    if h.last_good is not None and h.last_good["feed_built_at"]:
        parts.append(f"NSE last rebuilt it {ist(h.last_good['feed_built_at'])}")
    if h.failures_in_a_row:
        last_error = h.last_attempt["error"] if h.last_attempt is not None else ""
        parts.append(f"{h.failures_in_a_row} failed in a row, latest: {last_error}")
    c = h.last_24h
    parts.append(f"last 24 h: {c['ok']} ok, {c['stale']} stale, {c['error']} failed")
    return "; ".join(parts)


def health_report(conn: sqlite3.Connection, now: datetime) -> tuple[str, int]:
    feeds, captures, level = evaluate(conn, now)
    lines = [f"IPO feed health at {ist(now)}"]
    for h in feeds:
        lines.append(f"  {h.feed:16s} {h.verdict:12s} {_detail(h, now)}")
    lines.append("Pre-midnight Circulars capture (a good fetch 23:30-23:59 IST):")
    if captures:
        lines.append("  " + ", ".join(f"{day:%d-%b} {'captured' if ok else 'MISSED'}" for day, ok in captures))
    else:
        lines.append("  no completed day to check yet")
    lines.append(f"Overall: {OVERALL[level]} (exit {level})")
    return "\n".join(lines), level


def summary_line(conn: sqlite3.Connection, now: datetime) -> str:
    feeds, captures, level = evaluate(conn, now)
    verdicts = ", ".join(f"{h.feed} {h.verdict}" for h in feeds)
    return f"Feed health: {OVERALL[level]} ({verdicts}); details: python3 -m catalystiq.ipo health"


def failures_report(conn: sqlite3.Connection, now: datetime, days: int) -> str:
    since = now - timedelta(days=days)
    lines = [f"IPO feed problems in the last {days} days (since {ist(since)})"]
    for feed in config.IPO_FEEDS:
        rows = conn.execute("SELECT * FROM ipo_fetch_log WHERE feed=? AND started_at >= ? "
                            "AND status IN ('error','stale') ORDER BY id", (feed, utc_iso(since))).fetchall()
        errors = [r for r in rows if r["status"] == "error"]
        stale = [r for r in rows if r["status"] == "stale"]
        pause = cooldown(IpoRepository(conn).recent_fetches(feed), now)
        lines.append(f"  {feed}")
        if not errors and not stale and pause is None:
            lines.append("    none")
            continue
        if errors:
            kinds = Counter(r["error_kind"] for r in errors)
            lines.append(f"    failed fetches: {len(errors)} (" +
                         ", ".join(f"{kind} {n}" for kind, n in sorted(kinds.items())) + ")")
            last = errors[-1]
            lines.append(f"    latest failure: {ist(last['started_at'])}  {last['error_kind']}: {last['error']}")
        if stale:
            lines.append(f"    stale fetches: {len(stale)} (NSE hadn't rebuilt the feed for 30+ minutes; "
                         f"what it listed was still stored)")
        if pause is not None:
            lines.append(f"    paused: no requests until {ist(pause.until)} after {pause.refusals} refusals in a row")
    lines.append("Runs skipped because the database was busy appear only in the log file.")
    return "\n".join(lines)
