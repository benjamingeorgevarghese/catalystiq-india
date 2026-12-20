"""The viewer's Review AI suggestions page: AI first, checks kept apart, unchecked shown as unchecked."""
import hashlib
from pathlib import Path

import pytest

from catalystiq.database.migrator import database_fingerprint
from catalystiq.importance import annotate as A
from catalystiq.importance import labels as L
from catalystiq.importance import predictions as P
from tests.importance.fakes import FakeModel, answer

APP = str(Path(__file__).resolve().parents[2] / "catalystiq" / "viewer" / "app.py")


@pytest.fixture(autouse=True)
def no_real_ipo_database(tmp_path, monkeypatch):
    monkeypatch.setenv("CATALYSTIQ_IPO_DB", str(tmp_path / "no_such_ipo.db"))


def open_page(main_db, monkeypatch):
    from streamlit.testing.v1 import AppTest
    monkeypatch.setenv("CATALYSTIQ_DB", str(main_db))
    at = AppTest.from_file(APP, default_timeout=60).run()
    return at.switch_page("views/ai_review.py").run()


def page_html(at) -> str:
    return " ".join(h.proto.body for h in at.main.get("html"))


def button(at, key):
    return next(b for b in at.button if b.key == key)


def run_ai(sampled, reply=None, limit=None):
    labels_conn, ai_conn = A.open_labels_readonly(sampled), P.connect(create=True)
    A.annotate(FakeModel(reply), labels_conn, ai_conn, "practice", limit=limit)
    labels_conn.close()
    ai_conn.close()


def test_without_a_sample_it_offers_to_draw(main_db, monkeypatch):
    at = open_page(main_db, monkeypatch)
    assert not at.exception, at.exception
    assert "First, draw the filings" in page_html(at)
    button(at, "rev-draw").click().run()
    assert not at.exception, at.exception
    assert "No AI suggestions yet" in page_html(at)
    assert "ai run --split practice --limit 5" in at.code[0].value


def test_check_keep_and_change_an_ai_suggestion(main_db, sampled, monkeypatch):
    run_ai(sampled)
    before_main = database_fingerprint(main_db)
    before_labels = hashlib.sha256(sampled.read_bytes()).hexdigest()
    at = open_page(main_db, monkeypatch)
    assert not at.exception, at.exception
    html = page_html(at)
    assert "<b>20</b> of 60 have an AI suggestion" in html and "<b>0</b> checked by you" in html
    assert "AI suggestion · not checked" in html and "AI suggests <b>High</b>" in html
    assert "The company reports a new order." in html and "<mark>" in html and "unverified" in html
    assert "Possibly significant" in html
    assert button(at, "rev-choice-high").label == "High · AI"
    assert "Positive" not in html                                           # direction is stored, not shown

    button(at, "rev-choice-high").click().run()                             # keep the AI's answer
    assert not at.exception, at.exception
    assert "<b>1</b> checked by you" in page_html(at)
    button(at, "rev-choice-low").click().run()                              # change another one
    conn = P.connect()
    decisions = sorted(r["decision"] for r in P.current_reviews(conn).values())
    conn.close()
    assert decisions == ["changed", "kept"]

    at.radio(key="rev-filter").set_value("Checked by you").run()
    html = page_html(at)
    assert "Checked by you: " in html and "AI suggestion · not checked" not in html
    assert database_fingerprint(main_db) == before_main
    assert hashlib.sha256(sampled.read_bytes()).hexdigest() == before_labels   # no blind label made
    lconn = L.connect()
    assert L.current_labels(lconn) == {}
    lconn.close()


def test_scorecard_never_calls_agreement_accuracy(main_db, sampled, monkeypatch):
    run_ai(sampled)
    html = page_html(open_page(main_db, monkeypatch))
    assert "Agreement with keyword rules" in html and "Not accuracy: two methods agreeing" in html
    assert "Not accuracy: you saw its answer first" in html
    assert "Not measured yet" in html


def test_a_filing_without_a_usable_answer_is_flagged_and_can_be_answered(main_db, sampled, monkeypatch):
    run_ai(sampled, reply=lambda user, n: "not json", limit=1)
    at = open_page(main_db, monkeypatch)
    assert not at.exception, at.exception
    html = page_html(at)
    assert "No usable AI answer" in html and "AI suggests" not in html
    button(at, "rev-choice-unclear").click().run()
    conn = P.connect()
    assert [r["decision"] for r in P.current_reviews(conn).values()] == ["no_suggestion"]
    conn.close()


def test_model_text_is_escaped(main_db, sampled, monkeypatch):
    run_ai(sampled, reply=lambda user, n: answer(user, explanation="<script>alert(1)</script>",
                                                 missing_information=["<img src=x onerror=alert(1)>"]))
    html = page_html(open_page(main_db, monkeypatch))
    assert "<script>alert(1)" not in html and "&lt;script&gt;" in html and "<img src=x" not in html


def test_a_wrong_ai_file_is_refused(main_db, sampled, monkeypatch):
    monkeypatch.setenv("CATALYSTIQ_AI_DB", str(sampled))                    # the labels file is not an AI file
    at = open_page(main_db, monkeypatch)
    assert not at.exception, at.exception
    assert "Cannot use the AI predictions file." in page_html(at)
