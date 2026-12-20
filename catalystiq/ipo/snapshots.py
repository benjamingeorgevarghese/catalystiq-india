"""Subscription snapshots: point-in-time, append-only (decision D2: the owner captures them).

The owner reads the figures on NSE's IPO page and records them with
`python3 -m catalystiq.ipo snapshot add`. Nothing here fetches anything.

Each capture becomes one immutable snapshot with two times:
  * as_of:       the time NSE's page states for the figures (entered in IST);
  * captured_at: when the owner recorded it here.

A mistake is fixed with a correction: a new snapshot that supersedes the old one.
Corrections form a chain; the database never edits or deletes a snapshot.

Point-in-time reads (`effective_snapshots`) take a cutoff and see only what had been
captured by then. Anything captured later, corrections included, cannot change a past
decision.
"""
from __future__ import annotations

import math
import sqlite3
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone

from catalystiq.ipo import config
from catalystiq.ipo.watcher.store import utc_iso

CATEGORIES = ("QIB", "QIB_EX_ANCHOR", "NII", "NII_BIG", "NII_SMALL", "RETAIL", "EMPLOYEE",
              "SHAREHOLDER", "POLICYHOLDER", "ANCHOR", "TOTAL")
SOURCE_KINDS = ("owner_capture", "official_document", "licensed_feed", "permitted_api")
_KEYS = {"times": "times_subscribed", "offered": "shares_offered", "bid": "shares_bid",
         "applications": "applications", "apps": "applications"}
_FUTURE_TOLERANCE = timedelta(minutes=5)


class SnapshotError(ValueError):
    """The snapshot was refused. Nothing was stored."""


@dataclass(frozen=True)
class SnapshotRow:
    category: str
    times_subscribed: float | None = None
    shares_offered: int | None = None
    shares_bid: int | None = None
    applications: int | None = None


def _int(text: str, key: str) -> int:
    cleaned = text.replace(",", "").replace("_", "")
    if not cleaned.isdigit():
        raise SnapshotError(f"{key}={text!r} is not a whole number")
    return int(cleaned)


def parse_row(spec: str) -> SnapshotRow:
    """Parse one --row value: "QIB times=75.48 offered=5,77,36,392 bid=4,35,77,45,428 applications=1,234".

    The category comes first. Then any of times / offered / bid / applications (or apps).
    Indian-style commas in numbers are fine; a trailing "x" on times is ignored.
    """
    tokens = spec.split()
    if not tokens:
        raise SnapshotError("empty --row")
    category = tokens[0].rstrip(":").upper()
    if category not in CATEGORIES:
        raise SnapshotError(f"unknown category {category!r}; use one of {', '.join(CATEGORIES)}")
    values: dict[str, float | int] = {}
    for token in tokens[1:]:
        key, sep, raw = token.partition("=")
        key = key.lower()
        if not sep or key not in _KEYS or not raw:
            raise SnapshotError(f"cannot read {token!r} in row {spec!r}; expected key=value with key one of "
                                f"times, offered, bid, applications")
        column = _KEYS[key]
        if column in values:
            raise SnapshotError(f"{key} given twice in row {spec!r}")
        if column == "times_subscribed":
            try:
                number = float(raw.lower().removesuffix("x").replace(",", ""))
            except ValueError:
                raise SnapshotError(f"times={raw!r} is not a number") from None
            if not math.isfinite(number) or number < 0:
                raise SnapshotError(f"times={raw!r} must be a finite number, zero or more")
            values[column] = number
        else:
            values[column] = _int(raw, key)
    row = SnapshotRow(category, **values)
    validate_row(row)
    return row


def validate_row(row: SnapshotRow) -> None:
    if row.shares_offered is not None and row.shares_offered <= 0:
        raise SnapshotError(f"{row.category}: offered must be more than zero")
    if row.times_subscribed is None and (row.shares_offered is None or row.shares_bid is None):
        raise SnapshotError(f"{row.category}: give times=, or both offered= and bid=")
    if None not in (row.times_subscribed, row.shares_offered, row.shares_bid):
        ratio = row.shares_bid / row.shares_offered
        if abs(ratio - row.times_subscribed) > 0.006 + 0.001 * row.times_subscribed:
            raise SnapshotError(f"{row.category}: times={row.times_subscribed} does not match bid/offered = "
                                f"{ratio:.4f}; check the numbers")


def parse_as_of_ist(text: str) -> datetime:
    """'YYYY-MM-DD HH:MM' (or with T, or with seconds) in IST -> an aware UTC datetime."""
    cleaned = text.strip().replace("T", " ")
    for pattern in ("%Y-%m-%d %H:%M", "%Y-%m-%d %H:%M:%S"):
        try:
            naive = datetime.strptime(cleaned, pattern)
        except ValueError:
            continue
        return naive.replace(tzinfo=config.EXCHANGE_TZ).astimezone(timezone.utc)
    raise SnapshotError(f"{text!r} is not a time; use 'YYYY-MM-DD HH:MM' in IST")


def add_snapshot(conn: sqlite3.Connection, *, issue_id: int, as_of_ist: str, rows: list[SnapshotRow],
                 source_ref: str, captured_at: datetime | None = None, source_kind: str = "owner_capture",
                 is_final: bool = False, supersedes: int | None = None, notes: str | None = None) -> int:
    """Validate everything first, then store the snapshot and all its rows in one transaction."""
    captured_at = captured_at or datetime.now(timezone.utc)
    if source_kind not in SOURCE_KINDS:
        raise SnapshotError(f"unknown source kind {source_kind!r}")
    if not source_ref or not source_ref.strip():
        raise SnapshotError("--source is required (where the figures were read, e.g. 'NSE IPO page')")
    if not rows:
        raise SnapshotError("at least one --row is required")
    categories = [r.category for r in rows]
    if len(set(categories)) != len(categories):
        raise SnapshotError(f"a category appears twice: {categories}")
    for row in rows:
        validate_row(row)
    as_of = parse_as_of_ist(as_of_ist)
    if as_of > captured_at + _FUTURE_TOLERANCE:
        raise SnapshotError(f"--as-of {as_of_ist} IST is in the future")
    if conn.execute("SELECT 1 FROM ipo_issues WHERE id=?", (issue_id,)).fetchone() is None:
        raise SnapshotError(f"there is no issue #{issue_id}; see `python3 -m catalystiq.ipo issues`")
    if supersedes is not None:
        old = conn.execute("SELECT issue_id FROM ipo_subscription_snapshots WHERE id=?", (supersedes,)).fetchone()
        if old is None:
            raise SnapshotError(f"there is no snapshot #{supersedes} to correct")
        if old[0] != issue_id:
            raise SnapshotError(f"snapshot #{supersedes} belongs to issue #{old[0]}, not #{issue_id}")
        if conn.execute("SELECT 1 FROM ipo_subscription_snapshots WHERE supersedes_snapshot_id=?",
                        (supersedes,)).fetchone():
            raise SnapshotError(f"snapshot #{supersedes} was already corrected; correct the latest one instead")
    with conn:
        cur = conn.execute(
            """INSERT INTO ipo_subscription_snapshots (issue_id, source_kind, source_ref, as_of, as_of_raw,
                 captured_at, is_final, row_count, supersedes_snapshot_id, notes) VALUES (?,?,?,?,?,?,?,?,?,?)""",
            (issue_id, source_kind, source_ref.strip(), utc_iso(as_of), as_of_ist.strip(), utc_iso(captured_at),
             int(is_final), len(rows), supersedes, notes))
        snapshot_id = cur.lastrowid
        conn.executemany(
            """INSERT INTO ipo_subscription_rows (snapshot_id, category, shares_offered, shares_bid,
                 times_subscribed, applications) VALUES (?,?,?,?,?,?)""",
            [(snapshot_id, r.category, r.shares_offered, r.shares_bid, r.times_subscribed, r.applications)
             for r in rows])
    return snapshot_id


def effective_snapshots(conn: sqlite3.Connection, issue_id: int, cutoff: datetime) -> list[dict]:
    """Snapshots of an issue as they stood at `cutoff`, ordered by the time NSE stated.

    Only snapshots captured by the cutoff are seen. One that a correction replaced is hidden,
    but only if that correction was itself captured by the cutoff.
    """
    cut = utc_iso(cutoff)
    snaps = conn.execute(
        """SELECT s.* FROM ipo_subscription_snapshots s
           WHERE s.issue_id = ? AND s.captured_at <= ?
             AND NOT EXISTS (SELECT 1 FROM ipo_subscription_snapshots c
                             WHERE c.supersedes_snapshot_id = s.id AND c.captured_at <= ?)
           ORDER BY s.as_of, s.id""", (issue_id, cut, cut)).fetchall()
    out = []
    for s in snaps:
        rows = conn.execute("SELECT category, shares_offered, shares_bid, times_subscribed, applications "
                            "FROM ipo_subscription_rows WHERE snapshot_id=? ORDER BY category", (s["id"],))
        out.append({**dict(s), "rows": {r["category"]: dict(r) for r in rows}})
    return out


def latest_effective_snapshot(conn: sqlite3.Connection, issue_id: int, cutoff: datetime) -> dict | None:
    snaps = effective_snapshots(conn, issue_id, cutoff)
    return snaps[-1] if snaps else None
