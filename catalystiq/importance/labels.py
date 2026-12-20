"""The labels database (data/labels.db): the frozen sample of filings and the person's labels.

* Its own SQLite file, marked with its own application id, so it can never be mistaken for the main
  database (and the main database can never be opened as a labels database).
* `sample` rows are frozen once drawn: the text stored is exactly what the person saw, and exactly what an
  AI model will be given later, so every score is measured on the same questions.
* `labels` is append-only. Changing your mind adds a new row; the newest row for a filing is its label,
  and the history stays.
"""
from __future__ import annotations

import os
import sqlite3
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path

APPLICATION_ID = 0x4C424C31            # "LBL1"
SCHEMA_VERSION = 1
DEFAULT_PATH = Path(__file__).resolve().parents[2] / "data" / "labels.db"

IMPORTANCE = ("high", "medium", "low")
CHOICES = IMPORTANCE + ("unclear",)     # "unclear": the text shown does not say enough to judge
CHOICE_NAMES = {"high": "High", "medium": "Medium", "low": "Low", "unclear": "Can't tell"}

GUIDE_VERSION = "guide-v1"
GUIDE = {
    "high": "A shareholder would want to know today. Large orders or contracts, acquisitions, mergers or "
            "demergers, fund raising, buybacks, financial results, defaults, insolvency, fraud, regulator "
            "action, a key person (CEO, CFO, auditor) leaving.",
    "medium": "Worth knowing, but rarely news on its own. Board or director changes, credit ratings, dividends, "
              "bonuses and splits, press releases about the business, small orders, clarifications.",
    "low": "Routine paperwork. Trading-window notices, newspaper copies, certificates, meeting notices, "
           "analyst-meet schedules, record dates, interest or redemption payments, insider-trading forms.",
    "unclear": "The text shown does not say what happened (for example only \"Updates\"). Pick this rather than "
               "guess: the AI will only see this same text.",
}

# guide-v2 (docs/importance/guide_v2.md, approved 2026-12-20) for new filings only: sample-v2 onwards.
GUIDE_V2 = {
    "high": "A shareholder would want to know today. Always, even with no details: insolvency or CIRP, default, "
            "fraud, delisting, open offer or takeover, merger or amalgamation, demerger, a regulator's action "
            "against the company. Also financial results, a key person (CEO, MD, CFO, auditor) leaving, and orders, "
            "acquisitions, sales of a unit or fund raising when the details show they are large.",
    "medium": "Worth knowing, but rarely news on its own. Orders, acquisitions, sales of a unit or fund raising with "
              "no size or details; other director or KMP changes, also when they do not say who; credit and ESG "
              "ratings; exchange clarifications and replies; pending litigation; a new plant or start of "
              "production; agreements; press releases about the business.",
    "low": "Routine paperwork and follow-up steps of earlier events. Trading window, newspaper copies, certificates, "
           "meeting notices, analyst-meet schedules and transcripts, record dates, interest or redemption payments, "
           "insider-trading forms, security cover, IEPF transfers, ALM statements, ESOP grants, name or "
           "registered-office changes, buyback closure or post-buyback notices.",
    "unclear": "Only when the event itself cannot be identified from the subject or the text: \"Updates\", a "
               "Regulation 30 disclosure, \"Amendment(s)\", an outcome of a board meeting that does not say what was "
               "decided. A missing detail about a known event (who, how much) is never Can't tell.",
}
GUIDE_V2_RULES = (
    "Nothing named: Can't tell, only when the event itself cannot be identified (a Low kind named in the "
    "subject, such as \"Record Date Updates\", is Low).",
    "Always serious: High even with no details (insolvency, default, fraud, delisting, open offer, merger, demerger, "
    "regulator action).",
    "A High kind with no details (order of unstated value, unnamed acquisition or unit sold, fund raising with no "
    "amount): Medium.",
    "Details given: judge them. A stated size, party or effect decides between High and Medium.",
    "Follow-up steps of an earlier event: Low, unless it is an always-serious event.",
)
GUIDES = {"guide-v1": GUIDE, "guide-v2": GUIDE_V2}
GUIDE_RULES = {"guide-v1": (), "guide-v2": GUIDE_V2_RULES}


@dataclass(frozen=True)
class Sample:
    """One fixed sample of filings: its own labels file, the guide its labels follow and, for new samples, the
    published dates (IST, inclusive) it is drawn from."""
    version: str
    file: str
    env: str
    guide: str
    seed: int
    title: str
    first_day: str | None = None
    last_day: str | None = None


SAMPLES = {
    "sample-v1": Sample("sample-v1", "labels.db", "CATALYSTIQ_LABELS_DB", "guide-v1", 20261219,
                        "sample-v1: filings to 19 Dec 2026, guide-v1 (frozen)"),
    "sample-v2": Sample("sample-v2", "labels_v2.db", "CATALYSTIQ_LABELS_V2_DB", "guide-v2", 20261228,
                        "sample-v2: filings of 21-27 Dec 2026, guide-v2", "2026-12-21", "2026-12-27"),
}
CURRENT_SAMPLE = "sample-v2"
# Labels on these samples are final: candidate-v1 was judged against sample-v1 (docs/importance/candidate_v1.md).
FROZEN_SAMPLES = frozenset({"sample-v1"})


SCHEMA = """
CREATE TABLE sample (
  announcement_id INTEGER PRIMARY KEY,
  position        INTEGER NOT NULL UNIQUE CHECK (position >= 1),
  split           TEXT NOT NULL CHECK (split IN ('practice', 'test')),
  stratum         TEXT NOT NULL CHECK (stratum IN ('random', 'spread')),
  sample_version  TEXT NOT NULL,
  company         TEXT,
  subject         TEXT,
  text            TEXT,
  source_feed     TEXT NOT NULL,
  published_at    TEXT,
  added_at        TEXT NOT NULL
);
CREATE TABLE labels (
  id              INTEGER PRIMARY KEY,
  announcement_id INTEGER NOT NULL REFERENCES sample(announcement_id),
  importance      TEXT NOT NULL CHECK (importance IN ('high', 'medium', 'low', 'unclear')),
  guide_version   TEXT NOT NULL,
  labelled_at     TEXT NOT NULL
);
CREATE INDEX labels_by_filing ON labels (announcement_id, id);
CREATE TRIGGER sample_frozen BEFORE UPDATE ON sample
  BEGIN SELECT RAISE(ABORT, 'sample: rows are frozen once drawn'); END;
CREATE TRIGGER sample_no_delete BEFORE DELETE ON sample
  BEGIN SELECT RAISE(ABORT, 'sample: rows may not be deleted'); END;
CREATE TRIGGER labels_no_update BEFORE UPDATE ON labels
  BEGIN SELECT RAISE(ABORT, 'labels: append-only, add a new label instead'); END;
CREATE TRIGGER labels_no_delete BEFORE DELETE ON labels
  BEGIN SELECT RAISE(ABORT, 'labels: append-only, add a new label instead'); END;
"""


class LabelsError(Exception):
    """The labels database is missing, or the file is not a labels database."""


def labels_db_path(sample: str | None = None) -> Path:
    """The labels file of `sample` (default: the current sample). Each sample has its own file."""
    s = SAMPLES[sample or CURRENT_SAMPLE]
    return Path(os.environ.get(s.env) or DEFAULT_PATH.with_name(s.file))


def _utc_now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="microseconds")


def connect(path: str | Path | None = None, *, create: bool = False) -> sqlite3.Connection:
    """Open the labels database. With create=True a missing file is created with the schema.

    Refuses any existing file that is not a labels database (for example data/catalystiq.db), before
    writing anything to it.
    """
    p = Path(path) if path else labels_db_path()
    if not p.exists() and not create:
        raise LabelsError(f"no labels database yet: {p}")
    if p.exists():                       # check an existing file read-only first, so a wrong file is never written
        probe = sqlite3.connect(p.resolve().as_uri() + "?mode=ro", uri=True)
        try:
            app = probe.execute("PRAGMA application_id").fetchone()[0]
            used = probe.execute("SELECT count(*) FROM sqlite_master").fetchone()[0] > 0
        except sqlite3.DatabaseError as exc:
            raise LabelsError(f"not a labels database (refused to use it): {p}") from exc
        finally:
            probe.close()
        if app != APPLICATION_ID and used:
            raise LabelsError(f"not a labels database (refused to use it): {p}")
    if create:
        p.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(p, check_same_thread=False)
    conn.row_factory = sqlite3.Row
    try:
        app = conn.execute("PRAGMA application_id").fetchone()[0]
        version = conn.execute("PRAGMA user_version").fetchone()[0]
        has_objects = conn.execute("SELECT count(*) FROM sqlite_master").fetchone()[0] > 0
        if app == 0 and version == 0 and not has_objects:           # brand-new, empty file
            if not create:
                raise LabelsError(f"empty file, not a labels database: {p}")
            conn.executescript(SCHEMA)
            conn.execute(f"PRAGMA application_id = {APPLICATION_ID}")
            conn.execute(f"PRAGMA user_version = {SCHEMA_VERSION}")
            conn.commit()
        elif app != APPLICATION_ID:
            raise LabelsError(f"not a labels database (refused to use it): {p}")
        elif version != SCHEMA_VERSION:
            raise LabelsError(f"labels database is at version {version}; this code needs {SCHEMA_VERSION}: {p}")
        conn.execute("PRAGMA foreign_keys = ON")
    except Exception:
        conn.close()
        raise
    return conn


def sample_rows(conn) -> list[dict]:
    return [dict(r) for r in conn.execute("SELECT * FROM sample ORDER BY position")]


def current_labels(conn) -> dict[int, str]:
    """The newest label for each labelled filing."""
    return {r[0]: r[1] for r in conn.execute(
        "SELECT l.announcement_id, l.importance FROM labels l "
        "WHERE l.id = (SELECT max(id) FROM labels WHERE announcement_id = l.announcement_id)")}


class FrozenSample(LabelsError):
    """The filing belongs to a sample whose labels are final."""


def record_label(conn, announcement_id: int, importance: str, *, at: str | None = None) -> None:
    """Add a label. It follows the guide of the filing's sample; a frozen sample takes no new labels."""
    if importance not in CHOICES:
        raise ValueError(f"unknown label {importance!r}; use one of {', '.join(CHOICES)}")
    row = conn.execute("SELECT sample_version FROM sample WHERE announcement_id = ?", (int(announcement_id),)).fetchone()
    version = row[0] if row else None
    if version in FROZEN_SAMPLES:
        raise FrozenSample(f"{version} is frozen: its labels are final, so no label was added")
    guide = SAMPLES[version].guide if version in SAMPLES else GUIDE_VERSION
    conn.execute("INSERT INTO labels (announcement_id, importance, guide_version, labelled_at) VALUES (?, ?, ?, ?)",
                 (int(announcement_id), importance, guide, at or _utc_now()))
    conn.commit()


def progress(conn) -> dict:
    rows = sample_rows(conn)
    labels = current_labels(conn)
    counts = {c: sum(1 for v in labels.values() if v == c) for c in CHOICES}
    return {"total": len(rows), "labelled": len(labels), "counts": counts,
            "test": sum(1 for r in rows if r["split"] == "test"),
            "practice": sum(1 for r in rows if r["split"] == "practice")}
