"""The alerts' own memory (data/alerts.db): what was found and sent, how deep each fall has been, and whether the
IPO feed can be read.

Finding and sending are separate. An alert is stored once, when it is found; each channel then has its own record of
what it delivered. So a phone message that fails is tried again on the next run, without repeating the Mac's.
"""
from __future__ import annotations

import sqlite3
from datetime import datetime, timezone
from decimal import Decimal
from pathlib import Path

from .ipos import FeedState
from .rules import Alert

APPLICATION_ID = 0x414C5254            # "ALRT"
SCHEMA_VERSION = 1
DEFAULT_PATH = Path(__file__).resolve().parents[2] / "data" / "alerts.db"

SCHEMA = """
CREATE TABLE alerts (
  id         INTEGER PRIMARY KEY,
  key        TEXT NOT NULL UNIQUE,
  title      TEXT NOT NULL,
  body       TEXT NOT NULL,
  link       TEXT,
  created_at TEXT NOT NULL
);
CREATE TABLE deliveries (
  alert_id INTEGER NOT NULL REFERENCES alerts(id),
  channel  TEXT NOT NULL,
  sent_at  TEXT NOT NULL,
  PRIMARY KEY (alert_id, channel)
);
CREATE TABLE levels (
  holding   TEXT PRIMARY KEY,
  buy_price TEXT NOT NULL,
  step      INTEGER NOT NULL
);
CREATE TABLE ipo_feed (
  id       INTEGER PRIMARY KEY CHECK (id = 1),
  tried_at TEXT NOT NULL,
  ok_at    TEXT,
  failures INTEGER NOT NULL,
  refusals INTEGER NOT NULL,
  problem  TEXT
);
"""


class StoreError(Exception):
    """The file is not an alerts database."""


def _utc(at: datetime) -> str:
    return at.astimezone(timezone.utc).isoformat(timespec="microseconds")


def connect(path: str | Path | None = None) -> sqlite3.Connection:
    """Open the alerts database, creating it the first time. Refuses any other database before writing to it."""
    p = Path(path) if path else DEFAULT_PATH
    p.parent.mkdir(parents=True, exist_ok=True)
    if p.exists() and p.stat().st_size:
        probe = sqlite3.connect(p.resolve().as_uri() + "?mode=ro", uri=True)
        try:
            mark = tuple(probe.execute(f"PRAGMA {name}").fetchone()[0] for name in ("application_id", "user_version"))
        except sqlite3.DatabaseError as exc:
            raise StoreError(f"not an alerts database (left untouched): {p}") from exc
        finally:
            probe.close()
        if mark != (APPLICATION_ID, SCHEMA_VERSION):
            raise StoreError(f"not an alerts database (left untouched): {p}")
    conn = sqlite3.connect(p, timeout=30)
    conn.row_factory = sqlite3.Row
    if conn.execute("PRAGMA application_id").fetchone()[0] == 0:
        conn.executescript(f"BEGIN; {SCHEMA} PRAGMA application_id = {APPLICATION_ID}; "
                           f"PRAGMA user_version = {SCHEMA_VERSION}; COMMIT;")
    conn.execute("PRAGMA foreign_keys = ON")
    return conn


def step(conn: sqlite3.Connection, holding: str, buy_price: Decimal) -> int:
    """The deepest fall already told for this holding; 0 if none, or if its buy price has changed since."""
    row = conn.execute("SELECT buy_price, step FROM levels WHERE holding = ?", (holding,)).fetchone()
    return row["step"] if row and Decimal(row["buy_price"]) == buy_price else 0


def save(conn: sqlite3.Connection, alerts: list[Alert], steps: dict[str, tuple[Decimal, int]], at: datetime) -> int:
    """Store the alerts not known yet and the new steps, together or not at all. Returns how many alerts were new."""
    with conn:
        new = sum(conn.execute("INSERT INTO alerts (key, title, body, link, created_at) VALUES (?, ?, ?, ?, ?) "
                               "ON CONFLICT(key) DO NOTHING", (a.key, a.title, a.body, a.link, _utc(at))).rowcount
                  for a in alerts)
        conn.executemany("INSERT INTO levels (holding, buy_price, step) VALUES (?, ?, ?) "
                         "ON CONFLICT(holding) DO UPDATE SET buy_price = excluded.buy_price, step = excluded.step",
                         [(holding, str(price), n) for holding, (price, n) in steps.items()])
    return new


def ipo_feed(conn: sqlite3.Connection) -> FeedState:
    row = conn.execute("SELECT * FROM ipo_feed").fetchone()
    if not row:
        return FeedState()
    return FeedState(datetime.fromisoformat(row["tried_at"]), row["ok_at"] and datetime.fromisoformat(row["ok_at"]),
                     row["failures"], row["refusals"], row["problem"])


def save_ipo_feed(conn: sqlite3.Connection, state: FeedState) -> None:
    with conn:
        conn.execute("INSERT OR REPLACE INTO ipo_feed (id, tried_at, ok_at, failures, refusals, problem) "
                     "VALUES (1, ?, ?, ?, ?, ?)", (_utc(state.tried_at), state.ok_at and _utc(state.ok_at),
                                                   state.failures, state.refusals, state.problem))


def known(conn: sqlite3.Connection, keys: list[str]) -> set[str]:
    return {k for k in keys if conn.execute("SELECT 1 FROM alerts WHERE key = ?", (k,)).fetchone()}


def unsent(conn: sqlite3.Connection, channel: str, since: datetime) -> list[tuple[int, Alert]]:
    """Alerts found after `since` that this channel has not delivered yet, oldest first."""
    return [(r["id"], Alert(r["key"], r["title"], r["body"], r["link"])) for r in conn.execute(
        "SELECT * FROM alerts a WHERE created_at >= ? AND NOT EXISTS "
        "(SELECT 1 FROM deliveries d WHERE d.alert_id = a.id AND d.channel = ?) ORDER BY id", (_utc(since), channel))]


def mark_sent(conn: sqlite3.Connection, ids: list[int], channel: str, at: datetime) -> None:
    with conn:
        conn.executemany("INSERT INTO deliveries (alert_id, channel, sent_at) VALUES (?, ?, ?) ON CONFLICT DO NOTHING",
                         [(i, channel, _utc(at)) for i in ids])


def latest(conn: sqlite3.Connection, limit: int = 20) -> list[sqlite3.Row]:
    return conn.execute("SELECT a.*, (SELECT group_concat(channel, ', ') FROM deliveries d WHERE d.alert_id = a.id) "
                        "AS sent_to FROM alerts a ORDER BY id DESC LIMIT ?", (limit,)).fetchall()
