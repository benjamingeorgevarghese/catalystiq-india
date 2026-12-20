"""The viewer's Label filings page: draw, label, change a label, move around; NSE data never changes."""
from pathlib import Path

import pytest

from catalystiq.database.migrator import database_fingerprint
from catalystiq.importance import labels as L
from catalystiq.importance import sample as S

APP = str(Path(__file__).resolve().parents[2] / "catalystiq" / "viewer" / "app.py")


@pytest.fixture(autouse=True)
def no_real_ipo_database(tmp_path, monkeypatch):
    monkeypatch.setenv("CATALYSTIQ_IPO_DB", str(tmp_path / "no_such_ipo.db"))


def open_page(main_db, monkeypatch):
    from streamlit.testing.v1 import AppTest
    monkeypatch.setenv("CATALYSTIQ_DB", str(main_db))
    at = AppTest.from_file(APP, default_timeout=60).run()
    return at.switch_page("views/labelling.py").run()


def page_html(at) -> str:
    return " ".join(h.proto.body for h in at.main.get("html"))


def button(at, key):
    return next(b for b in at.button if b.key == key)


def test_draw_then_label_change_and_navigate(main_db, monkeypatch):
    before = database_fingerprint(main_db)
    at = open_page(main_db, monkeypatch)
    assert not at.exception, at.exception
    assert "Draw the filings" in [b.label for b in at.button]

    button(at, "lab-draw").click().run()
    assert not at.exception, at.exception
    html = page_html(at)
    assert "Filing 1 of 60" in html and "<b>0</b> of 60 labelled" in html
    conn = L.connect()
    first = L.sample_rows(conn)[0]
    conn.close()
    assert first["company"] in html

    button(at, "lab-choice-high").click().run()
    assert not at.exception, at.exception
    html = page_html(at)
    assert "Filing 2 of 60" in html and "<b>1</b> of 60 labelled" in html

    button(at, "lab-prev").click().run()
    assert "Filing 1 of 60" in page_html(at) and "Your label: <b>High</b>" in page_html(at)
    assert button(at, "lab-choice-high").proto.type == "primary"
    button(at, "lab-choice-unclear").click().run()
    conn = L.connect()
    assert L.current_labels(conn) == {first["announcement_id"]: "unclear"}
    conn.close()
    assert database_fingerprint(main_db) == before


def test_rules_guess_and_halves_are_never_shown(main_db, monkeypatch):
    at = open_page(main_db, monkeypatch)
    button(at, "lab-draw").click().run()
    html = page_html(at).lower()
    for word in ("practice", "spread", "rules-v1", "rules say", "stratum"):
        assert word not in html, word


def test_scorecard_appears_when_all_are_labelled(main_db, monkeypatch):
    main = S.open_main_readonly(main_db)
    conn = L.connect(create=True)
    S.draw_sample(main, conn, random_size=3, spread_size=3)
    for r in L.sample_rows(conn):
        L.record_label(conn, r["announcement_id"], "low")
    conn.close()
    main.close()
    html = page_html(open_page(main_db, monkeypatch))
    assert "All 6 filings are labelled." in html and "Rules baseline scorecard" in html


def test_company_text_is_escaped(main_db, tmp_path, monkeypatch):
    conn = L.connect(create=True)
    conn.execute("INSERT INTO sample (announcement_id, position, split, stratum, sample_version, company, subject, "
                 "text, source_feed, published_at, added_at) VALUES (1, 1, 'test', 'random', 'x', "
                 "'<script>alert(1)</script> Ltd', '<b>Updates</b>', '<img src=x onerror=alert(1)>', "
                 "'Online_announcements', NULL, 'now')")
    conn.commit()
    conn.close()
    html = page_html(open_page(main_db, monkeypatch))
    assert "<script>alert(1)" not in html and "&lt;script&gt;alert(1)&lt;/script&gt; Ltd" in html
    assert "<img src=x" not in html


def test_a_wrong_labels_file_is_refused_on_the_page(main_db, monkeypatch):
    monkeypatch.setenv("CATALYSTIQ_LABELS_DB", str(main_db))                 # pointing at the main database
    before = database_fingerprint(main_db)
    at = open_page(main_db, monkeypatch)
    assert not at.exception and "Cannot use the labels file." in page_html(at)
    assert database_fingerprint(main_db) == before


def test_the_glossary_explains_terms_without_rating_them(main_db, monkeypatch):
    import re
    from catalystiq.importance import glossary as G
    words = re.compile(r"\b(high|medium|low|important|importance|significant|routine|minor|major|material|"
                       r"matters?|serious|big|small|good|bad|positive|negative|price.sensitive)\b", re.I)
    for term, meaning in G.GLOSSARY:
        assert not words.search(meaning), (term, meaning)
    assert len({t for t, _ in G.GLOSSARY}) == len(G.GLOSSARY) >= 40
    at = open_page(main_db, monkeypatch)
    button(at, "lab-draw").click().run()
    assert "What the terms mean" in [e.label for e in at.expander]
    assert "Slump sale" in page_html(at)
    next(i for i in at.text_input if i.key == "lab-glossary-find").input("buyback").run()
    assert not at.exception, at.exception
    html = page_html(at)
    assert "Buyback" in html and "Slump sale" not in html


def test_blind_re_check_hides_the_first_label_and_keeps_both(main_db, monkeypatch):
    main = S.open_main_readonly(main_db)
    conn = L.connect(create=True)
    S.draw_sample(main, conn, random_size=6, spread_size=6)
    rows = L.sample_rows(conn)
    for r in rows[:-1]:
        L.record_label(conn, r["announcement_id"], "high")
    conn.close()
    main.close()
    tests = [r for r in rows if r["split"] == "test"]
    lo, hi = 2, rows[-2]["position"]
    want = [r for r in tests if lo <= r["position"] <= hi]
    assert want, "the sample should have labelled test filings in range"

    at = open_page(main_db, monkeypatch)
    next(t for t in at.toggle if t.key == "lab-recheck").set_value(True).run()
    next(n for n in at.number_input if n.key == "lab-rc-from").set_value(lo).run()
    next(n for n in at.number_input if n.key == "lab-rc-to").set_value(hi).run()
    assert not at.exception, at.exception
    for k, r in enumerate(want):
        html = page_html(at)
        assert f"<b>{k}</b> of {len(want)} re-checked" in html
        assert f"Re-check: filing {r['position']} of" in html and r["company"] in html
        assert "Your label:" not in html and "High <b>" not in html and "lab-prev" not in [b.key for b in at.button]
        assert all(button(at, f"lab-choice-{c}").proto.type == "secondary" for c in L.CHOICES)
        button(at, "lab-choice-low").click().run()
        assert not at.exception, at.exception
    assert "Nothing left to re-check in this range." in page_html(at)
    assert "practice" not in page_html(at).lower()

    conn = L.connect()
    current = L.current_labels(conn)
    history = conn.execute("SELECT announcement_id, importance FROM labels ORDER BY id").fetchall()
    conn.close()
    for r in want:
        assert current[r["announcement_id"]] == "low"
        assert [v for i, v in history if i == r["announcement_id"]] == ["high", "low"]
    others = [r for r in rows[:-1] if r not in want]
    assert all(current[r["announcement_id"]] == "high" for r in others)
    assert rows[-1]["announcement_id"] not in current       # never labelled: not part of a re-check

    next(t for t in at.toggle if t.key == "lab-recheck").set_value(False).run()
    assert "Filing " in page_html(at) and "lab-prev" in [b.key for b in at.button]
