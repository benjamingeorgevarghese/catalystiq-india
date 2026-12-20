"""AI-first review: flags, the queue, checks kept apart from blind labels, and a scorecard that never calls
agreement accuracy."""
import hashlib
import sqlite3

import pytest

from catalystiq.importance import annotate as A
from catalystiq.importance import labels as L
from catalystiq.importance import predictions as P
from catalystiq.importance import review as V
from tests.importance.fakes import FakeModel, answer


def suggestion(importance="medium", category="Other", confidence="High", ann_id=1):
    return {"announcement_id": ann_id, "id": 1, "importance": importance, "event_category": category,
            "confidence": confidence}


@pytest.mark.parametrize("s, rules, expected", [
    (None, "low", ["no_answer"]),
    (suggestion("high"), "high", ["significant"]),
    (suggestion("low", "Fund raising"), "low", ["significant"]),
    (suggestion("unclear"), "low", ["uncertain"]),
    (suggestion("medium", confidence="Low"), "medium", ["uncertain"]),
    (suggestion("high"), "low", ["significant", "disagree"]),
    (suggestion("low"), "high", ["disagree"]),
    (suggestion("low"), "low", []),                                     # routine: not flagged, still unchecked
    (suggestion("medium"), "high", []),                                 # one level apart is not flagged
])
def test_flags(s, rules, expected):
    assert V.flags(s, rules) == expected


def test_a_filing_never_asked_is_not_flagged_as_failed():
    assert V.flags(None, "low", asked=False) == []


def test_a_short_quote_is_flagged_for_a_check_unless_it_is_nse_s_whole_subject():
    s = dict(suggestion("high", "Dividend, bonus, split or buyback"), evidence_quote="Buyback")
    assert V.flags(s, "high", subject="Buyback") == ["significant"]
    assert V.flags(s, "high", subject="Updates") == ["significant", "short_quote"]
    assert V.flags(dict(suggestion("low"), evidence_quote="Copy of Newspaper Publication"), "low", subject="x") == []
    items = V.queue(rows(), {1: dict(suggestion("low", ann_id=1), evidence_quote="order")}, {}, unanswered=set())
    assert (items[0]["row"]["announcement_id"], items[0]["flags"]) == (1, ["short_quote"])


def rows():
    return [{"announcement_id": i, "position": i, "subject": "Updates", "split": "test" if i % 3 else "practice"}
            for i in range(1, 7)]


def test_queue_puts_unchecked_flagged_filings_first():
    sugg = {1: suggestion("low", ann_id=1), 2: suggestion("unclear", ann_id=2), 3: suggestion("high", ann_id=3),
            5: suggestion("high", ann_id=5)}
    reviews = {5: {"importance": "high", "decision": "kept"}}
    order = [it["row"]["announcement_id"] for it in V.queue(rows(), sugg, reviews, unanswered={4})]
    assert order == [4, 3, 2, 1, 6, 5]      # no answer, significant, unsure, routine, never asked, then checked


@pytest.fixture
def run(sampled):
    labels_conn = A.open_labels_readonly(sampled)
    ai_conn = P.connect(create=True)
    A.annotate(FakeModel(), labels_conn, ai_conn, "practice")              # every suggestion says High
    yield labels_conn, ai_conn
    labels_conn.close()
    ai_conn.close()


def test_a_check_is_stored_apart_and_never_becomes_a_blind_label(run, sampled):
    labels_conn, ai_conn = run
    before = hashlib.sha256(sampled.read_bytes()).hexdigest()
    s = next(iter(P.suggestions(ai_conn).values()))
    assert P.record_review(ai_conn, s["announcement_id"], "high", s) == "kept"
    assert P.record_review(ai_conn, s["announcement_id"], "low", s) == "changed"        # newest counts
    review = P.current_reviews(ai_conn)[s["announcement_id"]]
    assert (review["importance"], review["decision"], review["ai_importance"], review["attempt_id"]) == \
        ("low", "changed", "high", s["id"])
    assert labels_conn.execute("SELECT count(*) FROM labels").fetchone()[0] == 0        # no blind label made
    assert hashlib.sha256(sampled.read_bytes()).hexdigest() == before
    for sql in ("UPDATE reviews SET importance='high'", "DELETE FROM reviews"):
        with pytest.raises(sqlite3.IntegrityError):
            ai_conn.execute(sql)


def test_checks_are_validated(run):
    _, ai_conn = run
    s = next(iter(P.suggestions(ai_conn).values()))
    with pytest.raises(ValueError):
        P.record_review(ai_conn, s["announcement_id"], "very high", s)
    with pytest.raises(ValueError):
        P.record_review(ai_conn, s["announcement_id"] + 1, "high", s)                    # another filing's suggestion
    assert P.record_review(ai_conn, 999999, "low", None) == "no_suggestion"
    with pytest.raises(sqlite3.IntegrityError):                                         # "kept" must match the AI
        ai_conn.execute("INSERT INTO reviews (announcement_id, attempt_id, ai_importance, importance, decision, "
                        "guide_version, reviewed_at) VALUES (1, ?, 'high', 'low', 'kept', 'g', 'now')", (s["id"],))


def test_unchecked_suggestions_are_not_counted_as_checks(run):
    labels_conn, ai_conn = run
    rows_ = [dict(r) for r in labels_conn.execute("SELECT * FROM sample")]
    s = V.scorecard(rows_, P.suggestions(ai_conn), P.current_reviews(ai_conn), blind={})
    assert s["suggested"] == 20 and s["checked"] == 0 and s["kept"]["n"] == 0


def test_only_blind_labels_made_before_a_check_count_as_independent():
    class Conn:
        def execute(self, sql):
            return [(1, "high", "2026-12-19T10:00"), (2, "low", "2026-12-19T12:00"), (2, "medium", "2026-12-19T09:00"),
                    (3, "low", "2026-12-19T08:00")]
    first_review = {1: "2026-12-19T11:00", 2: "2026-12-19T11:00"}
    # filing 1: labelled before its check -> counts; filing 2: newest before the check is "medium"; 3: never checked
    assert V.independent_labels(Conn(), first_review) == {1: "high", 2: "medium", 3: "low"}


def test_scorecard_keeps_agreement_checks_and_accuracy_apart():
    rows_ = [{"announcement_id": i, "position": i, "subject": "Trading Window" if i <= 20 else "Acquisition",
              "split": "test"} for i in range(1, 41)]                     # rules: Low for 1-20, High for 21-40
    sugg = {i: suggestion("low" if i <= 30 else "high", ann_id=i) for i in range(1, 41)}
    reviews = {i: {"importance": "low", "decision": "kept"} for i in range(1, 6)}
    reviews.update({i: {"importance": "medium", "decision": "changed"} for i in range(31, 36)})
    blind = {i: "low" for i in range(1, 21)} | {i: "high" for i in range(21, 41)}
    s = V.scorecard(rows_, sugg, reviews, blind)
    assert (s["agreement"]["hits"], s["agreement"]["n"]) == (30, 40)      # AI vs rules
    assert (s["kept"]["hits"], s["kept"]["n"]) == (5, 10)                 # your checks
    ref = s["reference"]
    assert (ref["ai"]["hits"], ref["ai"]["n"], ref["rules"]["hits"]) == (30, 40, 40)
    assert ref["ai"]["enough"] and ref["ai"]["margin"] > 0
    text = V.format_scorecard(s)
    assert "1. Agreement with the keyword rules (rules-v1) - not accuracy" in text
    assert "2. Your checks - not accuracy" in text
    assert "AI matches your blind label:  75% (30 of 40" in text
    assert "not objective truth" in text


def test_reference_accuracy_is_not_claimed_without_blind_labels_and_flags_small_counts():
    rows_ = [{"announcement_id": i, "position": i, "subject": "Updates", "split": "test"} for i in range(1, 11)]
    sugg = {i: suggestion("low", ann_id=i) for i in range(1, 11)}
    text = V.format_scorecard(V.scorecard(rows_, sugg, {}, {}))
    assert "Not measured yet" in text and "matches" not in text
    s = V.scorecard(rows_, sugg, {}, {i: "low" for i in range(1, 6)} | {6: "unclear"})
    assert (s["reference"]["ai"]["n"], s["reference"]["blind_cant_tell"]) == (5, 1)
    assert "too few to judge" in V.format_scorecard(s)


def test_practice_filings_never_count_towards_reference_accuracy():
    rows_ = [{"announcement_id": i, "position": i, "subject": "Updates", "split": "practice"} for i in range(1, 50)]
    s = V.scorecard(rows_, {i: suggestion("low", ann_id=i) for i in range(1, 50)}, {}, {i: "low" for i in range(1, 50)})
    assert s["reference"]["ai"]["n"] == 0


def test_the_blind_labelling_page_never_sees_ai_answers():
    from tests.test_isolation_guards import ROOT, _imported_modules
    found = _imported_modules(ROOT / "catalystiq" / "viewer" / "views" / "labelling.py")
    assert not found & {"catalystiq.importance.predictions", "catalystiq.importance.review",
                        "catalystiq.importance.annotate", "catalystiq.importance.models"}
    for name in ("labels.py", "sample.py", "rules.py", "score.py"):                     # nor the blind-label code
        found = _imported_modules(ROOT / "catalystiq" / "importance" / name)
        assert not any(m.endswith(("predictions", "review", "annotate", "models")) for m in found), name


def test_labels_module_is_unchanged_by_the_ai_work(sampled):
    conn = L.connect()
    assert [r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table' ORDER BY name")] == \
        ["labels", "sample"]
    conn.close()


def test_answer_helper_is_valid_for_every_sampled_filing(sampled):
    conn = A.open_labels_readonly(sampled)
    for r in conn.execute("SELECT * FROM sample"):
        assert A.check_output(answer(A.user_message(dict(r))), r["text"]).outcome == "ok"
    conn.close()
