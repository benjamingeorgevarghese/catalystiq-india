"""Draw the fixed sample of filings to label.

Which filings: company announcements (the Online_announcements feed), without mutual-fund NAV notices and
without the historical duplicate copies that the main database keeps only as evidence.

Two halves, so the scores mean something:
  * "random": picked at random, so it has the real day-to-day mix. Scores on this half are the honest
    picture of how a classifier would do on live filings.
  * "spread": picked evenly across NSE's subjects, so rare but important kinds (orders, acquisitions,
    fund raising) appear often enough to measure.

Each half is split into "practice" (one third: may be looked at while building and tuning a classifier)
and "test" (two thirds: only for the final score). The draw is seeded, so it can be repeated exactly,
and the filings are shown in a shuffled order that hides which half each one came from.

The main database is opened read-only (SQLite mode=ro): drawing the sample cannot change it.

Each sample version has its own labels file (labels.SAMPLES). sample-v2 onwards are drawn only from filings
published on a fixed run of days (IST, inclusive) after the previous candidate was frozen, so a new candidate is
judged on filings nobody has tuned anything on; such a sample can only be drawn once its last day is over.
"""
from __future__ import annotations

import random
import sqlite3
from collections import defaultdict
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

from catalystiq.importance.labels import SAMPLES, LabelsError, _utc_now

SAMPLE_VERSION = "sample-v1"
SEED = 20261219
RANDOM_SIZE = 150
SPREAD_SIZE = 150
TEST_SHARE = 2 / 3
FEED = "Online_announcements"
SKIP_SUBJECTS = ("Declaration of NAV",)
MAIN_SCHEMA = 3


def open_main_readonly(path: str | Path) -> sqlite3.Connection:
    p = Path(path)
    if not p.exists():
        raise LabelsError(f"main database not found: {p}")
    conn = sqlite3.connect(p.resolve().as_uri() + "?mode=ro", uri=True, check_same_thread=False)
    conn.row_factory = sqlite3.Row
    if conn.execute("PRAGMA user_version").fetchone()[0] < MAIN_SCHEMA:
        conn.close()
        raise LabelsError(f"main database is older than schema v{MAIN_SCHEMA}: {p}")
    return conn


IST = timezone(timedelta(hours=5, minutes=30))


def candidates(main, first_day: str | None = None, last_day: str | None = None) -> list[dict]:
    """Every filing that may be sampled, oldest first (a stable order for the seeded draw); with days given, only
    filings published on those days (IST dates, inclusive)."""
    marks = ",".join("?" * len(SKIP_SUBJECTS))
    days = ""
    params: tuple = (FEED, *SKIP_SUBJECTS)
    if first_day or last_day:
        days = "AND substr(a.published_at, 1, 10) BETWEEN ? AND ? "
        params += (first_day or "0000-00-00", last_day or "9999-99-99")
    return [dict(r) for r in main.execute(f"""
        SELECT a.id, COALESCE(NULLIF(a.company_name_clean, ''), a.title_raw) AS company, a.category AS subject,
               a.description AS text, a.source_feed, a.published_at
        FROM announcements a
        WHERE a.source_feed = ? AND COALESCE(a.category, '') NOT IN ({marks})
          AND NOT EXISTS (SELECT 1 FROM announcement_quality_flags f
                          WHERE f.announcement_id = a.id AND f.flag = 'historical_content_duplicate')
          {days}
        ORDER BY a.id""", params)]


def choose(pool: list[dict], *, seed: int = SEED, random_size: int = RANDOM_SIZE,
           spread_size: int = SPREAD_SIZE, test_share: float = TEST_SHARE) -> list[dict]:
    """Pick the sample from `pool`. Returns rows with stratum, split and position added."""
    rng = random.Random(seed)
    picked_random = rng.sample(pool, min(random_size, len(pool)))
    taken = {r["id"] for r in picked_random}

    groups: dict[str, list[dict]] = defaultdict(list)
    for r in pool:
        if r["id"] not in taken:
            groups[r["subject"] or ""].append(r)
    for g in groups.values():
        rng.shuffle(g)
    order = sorted(groups)
    rng.shuffle(order)
    picked_spread: list[dict] = []
    while len(picked_spread) < spread_size and any(groups.values()):   # one per subject per round
        for subject in order:
            if groups[subject] and len(picked_spread) < spread_size:
                picked_spread.append(groups[subject].pop())

    out = []
    for stratum, rows in (("random", picked_random), ("spread", picked_spread)):
        rows = list(rows)
        rng.shuffle(rows)
        n_test = round(len(rows) * test_share)
        out += [dict(r, stratum=stratum, split="test" if i < n_test else "practice") for i, r in enumerate(rows)]
    rng.shuffle(out)
    return [dict(r, position=i + 1) for i, r in enumerate(out)]


def today() -> date:
    """Today in India (IST), the calendar NSE's filing dates use."""
    return datetime.now(IST).date()


def ready_on(version: str) -> date | None:
    """The first IST day a dated sample may be drawn (the day after its last day); None if it has no days."""
    last = SAMPLES[version].last_day
    return date.fromisoformat(last) + timedelta(days=1) if last else None


def draw_sample(main, labels_conn, *, version: str = SAMPLE_VERSION, on: date | None = None, **options) -> int:
    """Draw the sample into an empty labels database. Refuses if a sample exists: it is drawn once."""
    if version not in SAMPLES:
        raise LabelsError(f"unknown sample {version!r}; use one of {', '.join(SAMPLES)}")
    if labels_conn.execute("SELECT count(*) FROM sample").fetchone()[0]:
        raise LabelsError("the sample is already drawn; it is fixed so every score uses the same filings")
    spec = SAMPLES[version]
    ready = ready_on(version)
    if ready and (on or today()) < ready:
        raise LabelsError(f"{version} uses filings published {spec.first_day} to {spec.last_day} (IST); it can be "
                          f"drawn from {ready.isoformat()}, once those days are complete")
    options.setdefault("seed", spec.seed)
    pool = candidates(main, spec.first_day, spec.last_day)
    if not pool:
        raise LabelsError(f"no company filings published {spec.first_day} to {spec.last_day} in the main database")
    rows = choose(pool, **options)
    now = _utc_now()
    labels_conn.executemany(
        "INSERT INTO sample (announcement_id, position, split, stratum, sample_version, company, subject, text, "
        "source_feed, published_at, added_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
        [(r["id"], r["position"], r["split"], r["stratum"], version, r["company"], r["subject"], r["text"],
          r["source_feed"], r["published_at"], now) for r in rows])
    labels_conn.commit()
    return len(rows)
