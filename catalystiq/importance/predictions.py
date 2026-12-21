"""The AI predictions database (data/ai_predictions.db): the AI's provisional answers and the person's checks
of them, kept apart from the independent human labels in data/labels.db.

* Its own SQLite file with its own application id: it refuses to open the labels database or the main NSE
  database, and they refuse it.
* `runs`: one row per model + runtime version + prompt + settings + split. Fixed once written.
* `attempts`: every call to the model, append-only, with the raw reply and why a reply was rejected. At most
  two attempts per filing per run, and at most one accepted answer per filing per run (enforced by the
  database, not only by the runner).
* `reviews`: the person's check of an AI suggestion, append-only; the newest row for a filing counts.
  A review is never a blind label: the person saw the AI's answer first.

Nothing here ever writes to data/labels.db.
"""
from __future__ import annotations

import fcntl
import json
import os
import sqlite3
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path

from catalystiq.importance.labels import CHOICES, GUIDE_VERSION

APPLICATION_ID = 0x41495031            # "AIP1"
SCHEMA_VERSION = 1
DEFAULT_PATH = Path(__file__).resolve().parents[2] / "data" / "ai_predictions.db"
MAX_ATTEMPTS = 2
OUTCOMES = ("ok", "invalid_json", "wrong_format", "missing_evidence", "failed_inference")
OUTCOME_NAMES = {"ok": "accepted", "invalid_json": "not JSON", "wrong_format": "wrong format",
                 "missing_evidence": "quote not in the text", "failed_inference": "model error"}

_LEVELS = "('high', 'medium', 'low', 'unclear')"
SCHEMA = f"""
CREATE TABLE runs (
  id               INTEGER PRIMARY KEY,
  split            TEXT NOT NULL CHECK (split IN ('practice', 'test')),
  sample_version   TEXT NOT NULL,
  provider         TEXT NOT NULL,
  model            TEXT NOT NULL,
  model_digest     TEXT NOT NULL,
  runtime_version  TEXT NOT NULL,
  prompt_version   TEXT NOT NULL,
  prompt_sha256    TEXT NOT NULL,
  output_version   TEXT NOT NULL,
  guide_version    TEXT NOT NULL,
  settings_json    TEXT NOT NULL CHECK (json_valid(settings_json)),
  created_at       TEXT NOT NULL,
  UNIQUE (split, sample_version, provider, model, model_digest, runtime_version, prompt_sha256, settings_json)
);
CREATE TABLE attempts (
  id                  INTEGER PRIMARY KEY,
  run_id              INTEGER NOT NULL REFERENCES runs(id),
  announcement_id     INTEGER NOT NULL,
  text_sha256         TEXT NOT NULL,
  attempt_no          INTEGER NOT NULL CHECK (attempt_no BETWEEN 1 AND {MAX_ATTEMPTS}),
  outcome             TEXT NOT NULL CHECK (outcome IN {tuple(OUTCOMES)}),
  problem             TEXT,
  raw_output          TEXT,
  importance          TEXT CHECK (importance IS NULL OR importance IN {_LEVELS}),
  event_category      TEXT,
  potential_direction TEXT,
  explanation         TEXT,
  evidence_quote      TEXT,
  confidence          TEXT,
  missing_information TEXT CHECK (missing_information IS NULL OR json_valid(missing_information)),
  prompt_tokens       INTEGER,
  output_tokens       INTEGER,
  seconds             REAL,
  created_at          TEXT NOT NULL,
  UNIQUE (run_id, announcement_id, attempt_no),
  CHECK ((outcome = 'ok') = (importance IS NOT NULL))
);
CREATE UNIQUE INDEX one_answer_per_filing_per_run ON attempts (run_id, announcement_id) WHERE outcome = 'ok';
CREATE TABLE reviews (
  id              INTEGER PRIMARY KEY,
  announcement_id INTEGER NOT NULL,
  attempt_id      INTEGER REFERENCES attempts(id),
  ai_importance   TEXT CHECK (ai_importance IS NULL OR ai_importance IN {_LEVELS}),
  importance      TEXT NOT NULL CHECK (importance IN {_LEVELS}),
  decision        TEXT NOT NULL CHECK (decision IN ('kept', 'changed', 'no_suggestion')),
  guide_version   TEXT NOT NULL,
  reviewed_at     TEXT NOT NULL,
  CHECK ((decision = 'no_suggestion') = (attempt_id IS NULL)),
  CHECK (decision != 'kept' OR importance = ai_importance),
  CHECK (decision != 'changed' OR importance != ai_importance)
);
CREATE INDEX reviews_by_filing ON reviews (announcement_id, id);
CREATE TRIGGER runs_fixed BEFORE UPDATE ON runs
  BEGIN SELECT RAISE(ABORT, 'runs: fixed once written'); END;
CREATE TRIGGER runs_no_delete BEFORE DELETE ON runs
  BEGIN SELECT RAISE(ABORT, 'runs: may not be deleted'); END;
CREATE TRIGGER attempts_no_update BEFORE UPDATE ON attempts
  BEGIN SELECT RAISE(ABORT, 'attempts: append-only'); END;
CREATE TRIGGER attempts_no_delete BEFORE DELETE ON attempts
  BEGIN SELECT RAISE(ABORT, 'attempts: append-only'); END;
CREATE TRIGGER reviews_no_update BEFORE UPDATE ON reviews
  BEGIN SELECT RAISE(ABORT, 'reviews: append-only, add a new review instead'); END;
CREATE TRIGGER reviews_no_delete BEFORE DELETE ON reviews
  BEGIN SELECT RAISE(ABORT, 'reviews: append-only, add a new review instead'); END;
"""


class PredictionsError(Exception):
    """The predictions database is missing, or the file is not a predictions database."""


class DuplicateAnswer(PredictionsError):
    """This run already has an accepted answer, or used all its attempts, for this filing."""


def ai_db_path() -> Path:
    return Path(os.environ.get("CATALYSTIQ_AI_DB") or DEFAULT_PATH)


def utc_now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="microseconds")


def connect(path: str | Path | None = None, *, create: bool = False) -> sqlite3.Connection:
    """Open the predictions database; with create=True a missing file is created with the schema.

    Any existing file that is not a predictions database (the labels database, the main database) is
    refused after a read-only look, before anything is written to it.
    """
    p = Path(path) if path else ai_db_path()
    if not p.exists() and not create:
        raise PredictionsError(f"no AI predictions yet: {p}")
    if p.exists():
        probe = sqlite3.connect(p.resolve().as_uri() + "?mode=ro", uri=True)
        try:
            app = probe.execute("PRAGMA application_id").fetchone()[0]
            used = probe.execute("SELECT count(*) FROM sqlite_master").fetchone()[0] > 0
        except sqlite3.DatabaseError as exc:
            raise PredictionsError(f"not an AI predictions database (refused to use it): {p}") from exc
        finally:
            probe.close()
        if app != APPLICATION_ID and used:
            raise PredictionsError(f"not an AI predictions database (refused to use it): {p}")
    if create:
        p.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(p, check_same_thread=False, isolation_level=None)   # explicit transactions below
    conn.row_factory = sqlite3.Row
    try:
        app = conn.execute("PRAGMA application_id").fetchone()[0]
        version = conn.execute("PRAGMA user_version").fetchone()[0]
        if app == 0 and version == 0 and conn.execute("SELECT count(*) FROM sqlite_master").fetchone()[0] == 0:
            if not create:
                raise PredictionsError(f"empty file, not an AI predictions database: {p}")
            conn.execute("BEGIN")
            for statement in _statements(SCHEMA):
                conn.execute(statement)
            conn.execute(f"PRAGMA application_id = {APPLICATION_ID}")
            conn.execute(f"PRAGMA user_version = {SCHEMA_VERSION}")
            conn.execute("COMMIT")
        elif app != APPLICATION_ID:
            raise PredictionsError(f"not an AI predictions database (refused to use it): {p}")
        elif version != SCHEMA_VERSION:
            raise PredictionsError(f"AI predictions database is at version {version}; this code needs "
                                   f"{SCHEMA_VERSION}: {p}")
        conn.execute("PRAGMA foreign_keys = ON")
    except Exception:
        conn.close()
        raise
    return conn


def _statements(script: str) -> list[str]:
    out, buf = [], []
    for line in script.strip().splitlines():
        buf.append(line)
        joined = "\n".join(buf)
        if sqlite3.complete_statement(joined):
            out.append(joined)
            buf = []
    return out


def database_file(conn) -> Path:
    return Path(conn.execute("PRAGMA database_list").fetchone()["file"])


@contextmanager
def runner_lock(conn):
    """Only one AI run at a time on a predictions file (a second one is refused, not queued)."""
    lock_path = database_file(conn).with_suffix(".lock")
    with open(lock_path, "a+") as fh:
        try:
            fcntl.flock(fh, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError as exc:
            raise PredictionsError("another AI run is already going on this file; wait for it to finish") from exc
        try:
            yield
        finally:
            fcntl.flock(fh, fcntl.LOCK_UN)


# ------------------------------------------------------------------ runs and attempts
RUN_KEYS = ("split", "sample_version", "provider", "model", "model_digest", "runtime_version", "prompt_version",
            "prompt_sha256", "output_version", "guide_version", "settings_json")


def find_or_create_run(conn, identity: dict) -> int:
    values = [identity[k] for k in RUN_KEYS]
    found = conn.execute("SELECT id FROM runs WHERE split=? AND sample_version=? AND provider=? AND model=? AND "
                         "model_digest=? AND runtime_version=? AND prompt_sha256=? AND settings_json=?",
                         [identity[k] for k in ("split", "sample_version", "provider", "model", "model_digest",
                                                "runtime_version", "prompt_sha256", "settings_json")]).fetchone()
    if found:
        return found["id"]
    cur = conn.execute(f"INSERT INTO runs ({', '.join(RUN_KEYS)}, created_at) VALUES "
                       f"({', '.join('?' * len(RUN_KEYS))}, ?)", values + [utc_now()])
    return cur.lastrowid


def filing_state(conn, run_id: int, announcement_id: int) -> tuple[int, bool]:
    """(attempts used, has an accepted answer) for one filing in one run."""
    row = conn.execute("SELECT count(*) AS n, coalesce(sum(outcome = 'ok'), 0) AS ok FROM attempts "
                       "WHERE run_id = ? AND announcement_id = ?", (run_id, announcement_id)).fetchone()
    return row["n"], bool(row["ok"])


def record_attempt(conn, run_id: int, announcement_id: int, text_sha256: str, outcome: str, *,
                   problem: str | None = None, raw_output: str | None = None, answer: dict | None = None,
                   prompt_tokens=None, output_tokens=None, seconds=None) -> int:
    """Append one attempt. Refuses a filing that already has an accepted answer or used all its attempts."""
    if outcome not in OUTCOMES:
        raise ValueError(f"unknown outcome {outcome!r}")
    if (outcome == "ok") != (answer is not None):
        raise ValueError("an accepted attempt needs its answer, and only an accepted attempt has one")
    a = answer or {}
    conn.execute("BEGIN IMMEDIATE")
    try:
        used, has_ok = filing_state(conn, run_id, announcement_id)
        if has_ok or used >= MAX_ATTEMPTS:
            raise DuplicateAnswer(f"filing {announcement_id} is already done in run {run_id}")
        cur = conn.execute(
            "INSERT INTO attempts (run_id, announcement_id, text_sha256, attempt_no, outcome, problem, raw_output, "
            "importance, event_category, potential_direction, explanation, evidence_quote, confidence, "
            "missing_information, prompt_tokens, output_tokens, seconds, created_at) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (run_id, announcement_id, text_sha256, used + 1, outcome, problem,
             raw_output[:20000] if raw_output else raw_output, a.get("importance"), a.get("event_category"),
             a.get("potential_direction"), a.get("explanation"), a.get("evidence_quote"), a.get("confidence"),
             json.dumps(a["missing_information"]) if answer else None, prompt_tokens, output_tokens, seconds,
             utc_now()))
        conn.execute("COMMIT")
        return cur.lastrowid
    except Exception:
        conn.execute("ROLLBACK")
        raise


def runs(conn) -> list[dict]:
    return [dict(r) for r in conn.execute(
        "SELECT r.*, count(a.id) AS attempts, coalesce(sum(a.outcome = 'ok'), 0) AS accepted, "
        "count(DISTINCT a.announcement_id) AS filings FROM runs r LEFT JOIN attempts a ON a.run_id = r.id "
        "GROUP BY r.id ORDER BY r.id")]


def outcome_counts(conn, run_id: int) -> dict[str, int]:
    """Final outcome per filing in a run: 'ok' if accepted, else the outcome of its last attempt."""
    counts = {o: 0 for o in OUTCOMES}
    for row in conn.execute(
            "SELECT a.outcome FROM attempts a WHERE a.run_id = ? AND a.attempt_no = "
            "(SELECT max(attempt_no) FROM attempts WHERE run_id = a.run_id AND announcement_id = a.announcement_id)",
            (run_id,)):
        counts[row["outcome"]] += 1
    return counts


def finished_filings(conn, run_id: int) -> set[int]:
    """Filings this run will not call the model for again: accepted, or out of attempts."""
    return {r[0] for r in conn.execute(
        "SELECT announcement_id FROM attempts WHERE run_id = ? GROUP BY announcement_id "
        "HAVING sum(outcome = 'ok') > 0 OR count(*) >= ?", (run_id, MAX_ATTEMPTS))}


# ------------------------------------------------------------------ set-ups
# Everything that makes two runs comparable except the split (the same match practice_complete makes), so a
# set-up covers its practice run and its test run. Answers from different set-ups are never shown together.
SETUP_KEYS = ("provider", "model", "model_digest", "runtime_version", "prompt_sha256", "settings_json")


def setups(conn, sample_version: str) -> list[dict]:
    """The set-ups that have run on a sample, oldest first, each with the ids of its runs."""
    found: dict[tuple, dict] = {}
    for r in conn.execute("SELECT * FROM runs WHERE sample_version = ? ORDER BY id", (sample_version,)):
        setup = found.setdefault(tuple(r[k] for k in SETUP_KEYS), {
            "model": r["model"], "prompt_version": r["prompt_version"], "output_version": r["output_version"],
            "run_ids": []})
        setup["run_ids"].append(r["id"])
    return list(found.values())


def setup_label(setup: dict) -> str:
    ids = setup["run_ids"]
    runs_text = f"run{'s' if len(ids) > 1 else ''} {', '.join(map(str, ids))}"
    return f"{setup['model']} · {setup['prompt_version']} · {setup['output_version']} · {runs_text}"


def default_setup(conn, sample_version: str) -> dict | None:
    """The set-up of the person's latest check, so a later run does not take over a review in progress.
    Before any check: the newest set-up."""
    found = setups(conn, sample_version)
    if not found:
        return None
    last = conn.execute("SELECT a.run_id FROM reviews v JOIN attempts a ON a.id = v.attempt_id "
                        "JOIN runs r ON r.id = a.run_id WHERE r.sample_version = ? ORDER BY v.id DESC LIMIT 1",
                        (sample_version,)).fetchone()
    return next((s for s in found if last and last["run_id"] in s["run_ids"]), found[-1])


def _only(run_ids: list[int] | None, column: str) -> tuple[str, list[int]]:
    """SQL that limits a query to these runs; no limit when run_ids is None."""
    if run_ids is None:
        return "", []
    return f" AND {column} IN ({', '.join('?' * len(run_ids))})", list(run_ids)


def suggestions(conn, run_ids: list[int] | None = None) -> dict[int, dict]:
    """The newest accepted AI answer for each filing in these runs (all runs if None), with the run's model
    and prompt."""
    out = {}
    clause, values = _only(run_ids, "a.run_id")
    for r in conn.execute(
            "SELECT a.*, r.model, r.provider, r.prompt_version, r.split FROM attempts a JOIN runs r ON r.id = a.run_id "
            f"WHERE a.outcome = 'ok'{clause} ORDER BY a.id", values):
        d = dict(r)
        d["missing_information"] = json.loads(d["missing_information"] or "[]")
        out[d["announcement_id"]] = d
    return out


def unanswered(conn, run_ids: list[int] | None = None) -> set[int]:
    """Filings the model was asked about but never gave an accepted answer for."""
    clause, values = _only(run_ids, "run_id")
    return {r[0] for r in conn.execute(
        f"SELECT announcement_id FROM attempts WHERE 1{clause} GROUP BY announcement_id "
        "HAVING sum(outcome = 'ok') = 0", values)}


# ------------------------------------------------------------------ the person's checks
def record_review(conn, announcement_id: int, importance: str, suggestion: dict | None, *,
                  at: str | None = None, guide_version: str = GUIDE_VERSION) -> str:
    """Record the person's check of a filing. Returns the decision: kept, changed or no_suggestion."""
    if importance not in CHOICES:
        raise ValueError(f"unknown label {importance!r}; use one of {', '.join(CHOICES)}")
    if suggestion is not None and suggestion["announcement_id"] != announcement_id:
        raise ValueError("that AI suggestion belongs to another filing")
    if suggestion is None:
        decision, attempt_id, ai = "no_suggestion", None, None
    else:
        ai, attempt_id = suggestion["importance"], suggestion["id"]
        decision = "kept" if importance == ai else "changed"
    conn.execute("INSERT INTO reviews (announcement_id, attempt_id, ai_importance, importance, decision, "
                 "guide_version, reviewed_at) VALUES (?, ?, ?, ?, ?, ?, ?)",
                 (int(announcement_id), attempt_id, ai, importance, decision, guide_version, at or utc_now()))
    return decision


def current_reviews(conn, run_ids: list[int] | None = None) -> dict[int, dict]:
    """The newest check of each filing. With run_ids, only checks of answers from those runs, plus answers the
    person gave where these runs have no suggestion either."""
    if run_ids is None:
        return {r["announcement_id"]: dict(r) for r in conn.execute(
            "SELECT v.* FROM reviews v WHERE v.id = "
            "(SELECT max(id) FROM reviews WHERE announcement_id = v.announcement_id)")}
    answered = suggestions(conn, run_ids)
    out = {}
    for r in conn.execute("SELECT v.*, a.run_id FROM reviews v LEFT JOIN attempts a ON a.id = v.attempt_id "
                          "ORDER BY v.id"):
        own = r["run_id"] in run_ids
        if own or (r["attempt_id"] is None and r["announcement_id"] not in answered):
            out[r["announcement_id"]] = dict(r)
    return out


def first_reviewed_at(conn) -> dict[int, str]:
    return {r[0]: r[1] for r in conn.execute("SELECT announcement_id, min(reviewed_at) FROM reviews GROUP BY 1")}
