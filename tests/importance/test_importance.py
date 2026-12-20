"""Answer key, sample, rules baseline and scorecard for the filing-importance classifier."""
import sqlite3

import pytest

from catalystiq.database.migrator import database_fingerprint
from catalystiq.importance import __main__ as cli
from catalystiq.importance import labels as L
from catalystiq.importance import rules as R
from catalystiq.importance import sample as S
from catalystiq.importance import score as SC


def drawn(main_db, **options):
    main = S.open_main_readonly(main_db)
    conn = L.connect(create=True)
    S.draw_sample(main, conn, **options)
    main.close()
    return conn


# ---------------------------------------------------------------- labels database
def test_default_path_is_data_labels_db(monkeypatch):
    monkeypatch.delenv("CATALYSTIQ_LABELS_DB")
    assert L.labels_db_path() == L.DEFAULT_PATH and L.DEFAULT_PATH.parts[-2:] == ("data", "labels.db")


def test_missing_labels_database_is_not_created_without_asking(tmp_path):
    with pytest.raises(L.LabelsError, match="no labels database yet"):
        L.connect(tmp_path / "none.db")
    assert not (tmp_path / "none.db").exists()


def test_refuses_the_main_database_and_leaves_it_untouched(main_db):
    before = database_fingerprint(main_db)
    for create in (False, True):
        with pytest.raises(L.LabelsError, match="not a labels database"):
            L.connect(main_db, create=create)
    assert database_fingerprint(main_db) == before


def test_labels_are_append_only_and_the_newest_counts(main_db):
    conn = drawn(main_db)
    first = L.sample_rows(conn)[0]["announcement_id"]
    L.record_label(conn, first, "low")
    L.record_label(conn, first, "high")
    assert L.current_labels(conn) == {first: "high"}
    assert conn.execute("SELECT count(*) FROM labels").fetchone()[0] == 2
    with pytest.raises(sqlite3.IntegrityError, match="append-only"):
        conn.execute("UPDATE labels SET importance='low'")
    with pytest.raises(sqlite3.IntegrityError, match="append-only"):
        conn.execute("DELETE FROM labels")
    with pytest.raises(ValueError, match="unknown label"):
        L.record_label(conn, first, "very high")
    with pytest.raises(sqlite3.IntegrityError):                     # only filings in the sample can be labelled
        L.record_label(conn, 999999, "low")


def test_sample_rows_are_frozen(main_db):
    conn = drawn(main_db)
    with pytest.raises(sqlite3.IntegrityError, match="frozen"):
        conn.execute("UPDATE sample SET text='changed'")
    with pytest.raises(sqlite3.IntegrityError, match="may not be deleted"):
        conn.execute("DELETE FROM sample")


# ---------------------------------------------------------------- sample
def test_sample_reads_main_database_only_and_skips_nav_notices(main_db):
    before = database_fingerprint(main_db)
    conn = drawn(main_db, random_size=20, spread_size=20)
    rows = L.sample_rows(conn)
    assert database_fingerprint(main_db) == before
    assert len(rows) == 40 and len({r["announcement_id"] for r in rows}) == 40
    assert not [r for r in rows if r["subject"] == "Declaration of NAV"]
    assert [r["position"] for r in rows] == list(range(1, 41))
    assert all(r["text"].endswith(f"|SUBJECT: {r['subject']}") for r in rows)        # NSE's text, verbatim


def test_halves_and_splits(main_db):
    rows = L.sample_rows(drawn(main_db, random_size=21, spread_size=30))
    count = lambda stratum, split: sum(1 for r in rows if r["stratum"] == stratum and r["split"] == split)  # noqa: E731
    assert (count("random", "test"), count("random", "practice")) == (14, 7)
    assert (count("spread", "test"), count("spread", "practice")) == (20, 10)
    spread_subjects = [r["subject"] for r in rows if r["stratum"] == "spread"]
    assert len(set(spread_subjects)) == 10                                            # every subject appears
    assert max(map(spread_subjects.count, set(spread_subjects))) <= 4                 # round-robin, not one-heavy


def test_draw_is_repeatable_and_done_once(main_db, tmp_path):
    main = S.open_main_readonly(main_db)
    pool = S.candidates(main)
    assert S.choose(pool) == S.choose(pool)
    conn = L.connect(create=True)
    assert S.draw_sample(main, conn) == 60                                           # pool smaller than 300
    with pytest.raises(L.LabelsError, match="already drawn"):
        S.draw_sample(main, conn)


def test_historical_duplicate_copies_are_never_sampled(main_db, tmp_path):
    copy = tmp_path / "copy.db"
    src = sqlite3.connect(main_db)
    dst = sqlite3.connect(copy)
    src.backup(dst)
    victim = dst.execute("SELECT min(id) FROM announcements").fetchone()[0]
    dst.execute("INSERT INTO announcement_quality_flags (announcement_id, flag, severity, detector_version, "
                "detected_at) VALUES (?, 'historical_content_duplicate', 'info', 1, '2026-12-18')", (victim,))
    dst.commit()
    dst.close()
    src.close()
    main = S.open_main_readonly(copy)
    assert victim not in {r["id"] for r in S.candidates(main)}


# ---------------------------------------------------------------- rules baseline
@pytest.mark.parametrize("subject, level", [
    ("Bagging/Receiving of orders/contracts  (Sub-para 4-Para B)", "high"),
    ("Acquisition", "high"),
    ("Alteration Of Capital and Fund Raising-XBRL", "high"),
    ("Action(s) taken or orders passed", "high"),
    ("Confirmation of Redemption/Payment of Interest and Principal", "low"),
    ("Clarification - Financial Results", "medium"),
    ("Change in Directors/KMP/SMP/Auditor/RTA", "medium"),
    ("Credit Rating", "medium"),
    ("Press Release", "medium"),
    ("Trading Window-XBRL", "low"),
    ("Analysts/Institutional Investor Meet/Con. Call Updates", "low"),
    ("Updates", "low"),                      # the rules cannot read the text: subject alone says nothing
    ("General Updates", "low"),
    (None, "low"),
])
def test_rules_baseline(subject, level):
    assert R.predict(subject) == level


def test_rules_are_versioned():
    assert R.RULES_VERSION == "rules-v1" and R.DEFAULT in L.IMPORTANCE
    assert {level for level, _ in R.RULES} <= set(L.IMPORTANCE)


# ---------------------------------------------------------------- scorecard
def test_score_counts_agreement_caught_and_false_alarms():
    gold = {1: "high", 2: "high", 3: "medium", 4: "low", 5: "low", 6: "unclear"}
    predicted = {1: "high", 2: "low", 3: "high", 4: "low", 5: "low", 6: "high"}
    s = SC.score(gold, predicted)
    assert (s["scored"], s["unclear"], s["correct"]) == (5, 1, 3)
    assert s["agreement"] == pytest.approx(3 / 5)
    high = s["levels"]["high"]
    assert (high["labelled"], high["predicted"], high["both"]) == (2, 2, 1)
    assert high["recall"] == pytest.approx(0.5) and high["precision"] == pytest.approx(0.5)
    assert s["levels"]["medium"]["predicted"] == 0 and s["levels"]["medium"]["precision"] is None
    assert s["confusion"]["medium"]["high"] == 1
    assert "agreement 60% (3 of 5)" in SC.format_score("t", s)


def test_score_with_nothing_labelled():
    s = SC.score({}, {1: "high"})
    assert s["scored"] == 0 and s["agreement"] is None
    assert "nothing to score yet" in SC.format_score("t", s)


# ---------------------------------------------------------------- command line
def test_cli_sample_status_and_score(main_db, capsys):
    assert cli.main(["--db", str(main_db), "sample"]) == 0
    assert cli.main(["--db", str(main_db), "sample"]) == 1                           # once only
    assert "already drawn" in capsys.readouterr().err
    conn = L.connect()
    for r in L.sample_rows(conn)[:10]:
        L.record_label(conn, r["announcement_id"], "low")
    conn.close()
    assert cli.main(["status"]) == 0
    out = capsys.readouterr().out
    assert "Sample: 60 filings (40 test, 20 practice)" in out and "Labelled: 10 of 60" in out
    assert cli.main(["score", "--split", "all"]) == 0
    out = capsys.readouterr().out
    assert "Rules baseline (rules-v1), all filings" in out and "scored 10 filings" in out


def test_cli_refuses_without_a_sample(capsys):
    assert cli.main(["status"]) == 1
    assert "no labels database yet" in capsys.readouterr().err
