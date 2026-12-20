"""The viewer's IPOs page: read-only, facts only, exact quotes, honest empty states.

Every database here is built in tmp_path. Nothing opens the real data/ipo.db or data/catalystiq.db.
"""
from __future__ import annotations

import hashlib
import json
import re
import sqlite3
from datetime import datetime, timedelta
from pathlib import Path

import pytest

from catalystiq.database.migrator import database_fingerprint
from catalystiq.ipo import readonly
from catalystiq.ipo.db import create_ipo_database
from catalystiq.ipo.docs.extract import extract
from catalystiq.ipo.snapshots import add_snapshot, parse_row
from catalystiq.ipo.docs.views import format_details, format_upcoming
from catalystiq.viewer import queries as Q
from catalystiq.viewer import ui
from tests.test_viewer import APP, PAGES, db as stock_db_fixture   # noqa: F401  (the stock database fixture)

from . import excerpts as X
from .conftest import CIRCULARS_2330, CIRCULARS_URL, FIXTURE_NOW, OFFER_2330, OFFER_URL, Clock, FakeFetcher
from .test_ipo_details import LALBABA_ISSUE, LALBABA_PAGES, LALBABA_PROSPECTUS, VERITAS_ADV, VERITAS_ISSUE, _store
from .viewer_fixture import MEHTA_ISSUE, MILESTONE_ISSUE, build_full, build_watcher_db, cli_outputs

EXPECTED_CLI = json.loads((Path(__file__).parent / "fixtures" / "viewer_cli_expected.json").read_text())
PAGE_NOW = (FIXTURE_NOW + timedelta(minutes=15)).astimezone(Q.IST)       # 23:46 IST on 15-Dec-2026, after the rules ran


def feeds():
    return {OFFER_URL: OFFER_2330.read_bytes(), CIRCULARS_URL: CIRCULARS_2330.read_bytes()}


def make_ipo_file(path: Path, build=None) -> Path:
    """A real IPO database file: the watcher's feeds, plus whatever `build(conn, clock)` adds."""
    clock = Clock()
    conn = create_ipo_database(path)
    build_watcher_db(conn, feeds(), clock)
    if build:
        build(conn, clock)
    conn.commit()
    conn.close()
    return path


@pytest.fixture
def full_file(tmp_path):
    return make_ipo_file(tmp_path / "full.db", build_full)


@pytest.fixture
def stock_db(stock_db_fixture):
    return stock_db_fixture


@pytest.fixture(autouse=True)
def page_clock(monkeypatch):
    monkeypatch.setattr(Q, "now_ist", lambda: PAGE_NOW)


def open_page(page: str):
    from streamlit.testing.v1 import AppTest
    at = AppTest.from_file(APP, default_timeout=60).run()
    return at.switch_page(page).run()


def ipos_page(monkeypatch, ipo_path, stock_path=None, tmp_path=None):
    monkeypatch.setenv("CATALYSTIQ_IPO_DB", str(ipo_path))
    if stock_path is not None:
        monkeypatch.setenv("CATALYSTIQ_DB", str(stock_path))
    return open_page("views/ipos.py")


def heading(at) -> str:
    body = next(h.proto.body for h in at.main.get("html") if 'aria-level="1"' in h.proto.body)
    return body.split('aria-level="1">')[1].split("<")[0]


def main_html(at) -> str:
    return "\n".join(h.proto.body for h in at.main.get("html"))


def page_text(at) -> str:
    """Everything the page shows as text: HTML (tags removed), code blocks, tables and the selectbox."""
    import html as htmllib
    parts = [htmllib.unescape(re.sub(r"<[^>]+>", " ", main_html(at)))]
    parts += [c.value for c in at.main.get("code")]
    parts += [df.value.to_csv() for df in at.main.get("arrow_data_frame")]
    parts += [str(s.value) + " " + " ".join(map(str, s.options)) for s in at.selectbox]
    return "\n".join(parts)


# ---------------------------------------------------------------- 1. read-only
def test_the_connection_refuses_every_kind_of_write(full_file):
    conn = readonly.open_readonly(full_file)
    try:
        for sql in ("INSERT INTO ipo_quality_flags (flag, flagged_at, detail_json) VALUES ('x','2026-01-01','{}')",
                    "UPDATE ipo_issuers SET display_name = 'x'", "DELETE FROM ipo_events",
                    "CREATE TABLE sneaky (x)"):
            with pytest.raises(sqlite3.OperationalError, match="readonly"):
                conn.execute(sql)
    finally:
        conn.close()


# ---------------------------------------------------------------- 2. no writes to either live database
def test_rendering_every_page_changes_neither_database(full_file, stock_db, monkeypatch, tmp_path):
    folder = full_file.parent
    shas = {p: hashlib.sha256(p.read_bytes()).hexdigest() for p in (full_file,)}
    before_files = sorted(p.name for p in folder.iterdir())
    stock_before, stock_sha = database_fingerprint(stock_db), hashlib.sha256(stock_db.read_bytes()).hexdigest()
    stock_folder_before = list(stock_db.parent.iterdir())
    monkeypatch.setenv("CATALYSTIQ_IPO_DB", str(full_file))
    monkeypatch.setenv("CATALYSTIQ_DB", str(stock_db))
    for page, title in PAGES:
        at = open_page(page)
        assert not at.exception, (page, at.exception)
        assert heading(at) == title
    assert {p: hashlib.sha256(p.read_bytes()).hexdigest() for p in shas} == shas
    assert database_fingerprint(stock_db) == stock_before
    assert hashlib.sha256(stock_db.read_bytes()).hexdigest() == stock_sha
    # Opening a WAL-mode database read-only makes SQLite create an EMPTY -wal and a -shm sidecar (the stock
    # viewer does the same). They hold no data; what must never appear is a journal or a non-empty log.
    new_files = {p.name for p in tmp_path.rglob("*")} - {n for n in before_files} - {p.name for p in stock_folder_before}
    assert not [n for n in new_files if n.endswith("-journal")]
    assert all(p.stat().st_size == 0 for p in tmp_path.rglob("*-wal"))
    assert sorted(p.name for p in folder.iterdir() if not p.name.endswith(("-wal", "-shm"))) == before_files


# ---------------------------------------------------------------- 3. page states
def test_the_full_page_shows_facts_quotes_checks_and_feed_health(full_file, stock_db, monkeypatch):
    at = ipos_page(monkeypatch, full_file, stock_db)
    assert not at.exception, at.exception
    assert heading(at) == "IPOs"
    text = page_text(at)
    for part in ("Feed health", "Offer documents", "Circulars", "Healthy", "Upcoming dates", "Facts from documents",
                 "Arithmetic checks", "Timeline", "Documents", "Latest events",
                 "Lalbaba Engineering Limited", "₹400 – ₹422", "#11 p.12", "✓ all pass",
                 "Pre-midnight Circulars capture"):
        assert part in text, part
    assert at.selectbox[0].label == "IPO" and "Lalbaba" in at.selectbox[0].format_func(at.selectbox[0].value)
    assert ui.status("good", "ok") in main_html(at)
    ui_sidebar = " ".join(h.proto.body for h in at.sidebar.get("html"))
    assert "IPO facts, dates and sources" in ui_sidebar


def test_an_ipo_database_without_facts_explains_why(tmp_path, stock_db, monkeypatch):
    path = make_ipo_file(tmp_path / "bare.db")
    at = ipos_page(monkeypatch, path, stock_db)
    assert not at.exception, at.exception
    assert heading(at) == "IPOs"
    html = main_html(at)
    assert "No details yet." in html and "not downloaded" in html
    assert "No IPO dates in the next 14 days from checked document details. Dates appear here once an IPO&#x27;s " \
           "documents are downloaded and read." in html
    assert "Subscription" not in page_text(at)


def test_a_missing_file_shows_the_unavailable_screen_with_the_command(tmp_path, stock_db, monkeypatch):
    at = ipos_page(monkeypatch, tmp_path / "nope.db", stock_db)
    assert not at.exception, at.exception
    assert heading(at) == "IPOs"
    assert "python3 -m catalystiq.ipo migrate --create" in [c.value for c in at.main.get("code")]
    assert "cannot be shown" in main_html(at) and not (tmp_path / "nope.db").exists()


def test_a_database_at_the_wrong_version_shows_the_unavailable_screen(tmp_path, stock_db, monkeypatch):
    path = make_ipo_file(tmp_path / "old.db")
    conn = sqlite3.connect(path)
    conn.execute("PRAGMA user_version = 2")
    conn.commit()
    conn.close()
    at = ipos_page(monkeypatch, path, stock_db)
    assert not at.exception, at.exception
    assert heading(at) == "IPOs" and "cannot be shown" in main_html(at)
    assert "python3 -m catalystiq.ipo migrate" in [c.value for c in at.main.get("code")]


def test_the_stock_database_is_refused_as_the_ipo_database(stock_db, monkeypatch):
    before = hashlib.sha256(stock_db.read_bytes()).hexdigest()
    at = ipos_page(monkeypatch, stock_db, stock_db)
    assert not at.exception, at.exception
    assert heading(at) == "IPOs"
    assert "is not a CatalystIQ IPO database" in main_html(at) and "Facts from documents" not in page_text(at)
    assert hashlib.sha256(stock_db.read_bytes()).hexdigest() == before
    with pytest.raises(readonly.IpoUnavailable, match="not a CatalystIQ IPO database"):
        readonly.open_readonly(stock_db)


# ---------------------------------------------------------------- 4. quotes are verbatim
def test_every_stored_quote_reaches_the_page_unchanged(full_file, stock_db, monkeypatch):
    conn = readonly.open_readonly(full_file)
    quotes = [r[0] for r in conn.execute("SELECT DISTINCT quote FROM ipo_facts WHERE issue_id = ?", (LALBABA_ISSUE,))]
    conn.close()
    assert len(quotes) >= 5
    at = ipos_page(monkeypatch, full_file, stock_db)
    html = main_html(at)
    for quote in quotes:
        assert ui.esc(quote) in html, quote


def test_readonly_facts_return_the_quote_text_exactly(full_file):
    conn = readonly.open_readonly(full_file)
    try:
        stored = {r[0] for r in conn.execute("SELECT quote FROM ipo_facts WHERE issue_id = ?", (LALBABA_ISSUE,))}
        shown = {q["quote"] for row in readonly.facts(conn, LALBABA_ISSUE, PAGE_NOW)["rows"] for q in row["quotes"]}
    finally:
        conn.close()
    assert shown == stored


# ---------------------------------------------------------------- 5. conflicts are shown, not used
def test_documents_that_disagree_show_both_sources_and_are_not_used(full_file, stock_db, monkeypatch):
    conn = readonly.open_readonly(full_file)
    names = {i["id"]: i["company"] for i in readonly.issues(conn, PAGE_NOW)}
    conn.close()
    monkeypatch.setenv("CATALYSTIQ_IPO_DB", str(full_file))
    monkeypatch.setenv("CATALYSTIQ_DB", str(stock_db))
    from streamlit.testing.v1 import AppTest
    at = AppTest.from_file(APP, default_timeout=60).run().switch_page("views/ipos.py").run()
    at.selectbox[0].set_value(VERITAS_ISSUE).run()
    assert not at.exception, at.exception
    html = main_html(at)
    assert "Sources disagree: not used" in html
    assert "Fri 11-Dec-2026" in html and "Sat 12-Dec-2026" in html and "#10 p.2" in html and "#12 p.1" in html
    upcoming_card = html[html.index("Upcoming dates"):html.index('card-title">IPOs<', html.index("Upcoming dates"))]
    assert names[VERITAS_ISSUE] in upcoming_card and "documents disagree" in upcoming_card
    assert "11-Dec" not in upcoming_card and "Dec 11" not in upcoming_card and "Dec 12" not in upcoming_card
    conn = readonly.open_readonly(full_file)
    data = readonly.upcoming(conn, PAGE_NOW, 14)
    conn.close()
    assert [d["issue_id"] for d in data["disagreeing"]] == [VERITAS_ISSUE]
    assert VERITAS_ISSUE not in [d["issue_id"] for d in data["dates"]]


# ---------------------------------------------------------------- 6. arithmetic that does not add up
def test_figures_that_differ_show_a_critical_line(tmp_path, stock_db, monkeypatch):
    def build(conn, clock):
        _store(conn, clock, LALBABA_PROSPECTUS, {3: X.LALBABA_P3_0.replace("16,113,744*", "16,113,745*")})
        extract(conn, clock())
    path = make_ipo_file(tmp_path / "differs.db", build)
    at = ipos_page(monkeypatch, path, stock_db)
    assert not at.exception, at.exception
    html = main_html(at)
    assert ui.status("critical", "DIFFERS") in html
    assert "fresh issue + offer for sale = offer size (shares): 2,29,14,688 shares vs 2,29,14,687 shares" in html
    assert "⚠ differs" in page_text(at)


# ---------------------------------------------------------------- 7. subscription hidden until snapshots exist
def test_subscription_is_hidden_without_snapshots_and_a_plain_table_with_one(tmp_path, stock_db, monkeypatch, full_file):
    at = ipos_page(monkeypatch, full_file, stock_db)
    assert "Subscription" not in page_text(at)

    def build(conn, clock):
        build_full(conn, clock)
        add_snapshot(conn, issue_id=LALBABA_ISSUE, as_of_ist="2026-12-14 17:00", source_ref="NSE IPO page",
                     rows=[parse_row("RETAIL times=2.5 offered=100 bid=250 applications=12")],
                     captured_at=FIXTURE_NOW)
    path = make_ipo_file(tmp_path / "snap.db", build)
    at = ipos_page(monkeypatch, path, stock_db)
    assert not at.exception, at.exception
    assert "Subscription" in page_text(at) and "RETAIL" in page_text(at)
    for kind in ("arrow_vega_lite_chart", "arrow_area_chart", "arrow_bar_chart", "arrow_line_chart", "vega_lite_chart"):
        assert len(at.main.get(kind)) == 0, kind
    assert at.main.get("arrow_data_frame")
    conn = readonly.open_readonly(path)
    assert [s["id"] for s in readonly.snapshots(conn, LALBABA_ISSUE, PAGE_NOW)] == [1]
    assert readonly.snapshots(conn, MILESTONE_ISSUE, PAGE_NOW) == []
    conn.close()


# ---------------------------------------------------------------- 8. no advice words
FORBIDDEN = ("apply", "avoid", "score", "rank", "rating", "predict", "recommend", "buy", "sell", "subscribe")


def test_the_page_never_uses_advice_words(full_file, stock_db, monkeypatch):
    at = ipos_page(monkeypatch, full_file, stock_db)
    text = page_text(at).replace("No ratings or recommendations.", "")
    for word in FORBIDDEN:
        stem = re.escape(word)
        assert not re.search(rf"\b{stem}(s|ed|ing|ings|ation|ations)?\b", text, re.IGNORECASE), word


# ---------------------------------------------------------------- 9. the Terminal output is unchanged
def test_terminal_output_is_unchanged_by_the_data_functions():
    clock = Clock()
    conn = create_ipo_database(":memory:")
    build_watcher_db(conn, feeds(), clock)
    build_full(conn, clock)
    assert cli_outputs(conn, clock) == EXPECTED_CLI
    conn.close()


def test_terminal_details_and_upcoming_are_unchanged_for_figures_that_differ(tmp_path):
    clock = Clock()
    conn = create_ipo_database(":memory:")
    build_watcher_db(conn, feeds(), clock)
    _store(conn, clock, LALBABA_PROSPECTUS, {3: X.LALBABA_P3_0.replace("16,113,744*", "16,113,745*")})
    extract(conn, clock())
    text = format_details(conn, LALBABA_ISSUE, clock())
    assert "DIFFERS fresh issue + offer for sale = offer size (shares): 2,29,14,688 shares vs 2,29,14,687 shares" in text
    assert "ok      the offer price is inside the price band" not in text            # no band on this page
    assert format_upcoming(conn, clock(), 14).startswith("IPO dates from Tue 15-Dec-2026 to Tue 29-Dec-2026")
    conn.close()


# ---------------------------------------------------------------- 11. escaping
def test_company_names_are_escaped_on_the_page(tmp_path, stock_db, monkeypatch, full_file):
    evil = '<script>alert("x")</script>'
    conn = sqlite3.connect(full_file)
    conn.execute("DROP TRIGGER ipo_issuers_identity")          # this test's own copy: let the name be changed
    conn.execute("UPDATE ipo_issuers SET display_name = ? WHERE id = (SELECT issuer_id FROM ipo_issues WHERE id = ?)",
                 (evil, LALBABA_ISSUE))
    conn.commit()
    conn.close()
    at = ipos_page(monkeypatch, full_file, stock_db)
    assert not at.exception, at.exception
    html = main_html(at)
    assert evil not in html and "&lt;script&gt;" in html
