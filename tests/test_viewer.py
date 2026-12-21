"""Viewer: queries on real-shaped data, HTML safety, every page renders read-only, and the launcher."""
import os
import sqlite3
import sys
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

import pytest

from catalystiq.database.migrator import database_fingerprint, migrate_database
from catalystiq.viewer import __main__ as launcher
from catalystiq.viewer import queries as Q
from catalystiq.viewer import ui
from tests.identity_helpers import build_time, collect, feed_doc, make_legacy_db, open_repo

APP = str(Path(__file__).resolve().parent.parent / "catalystiq" / "viewer" / "app.py")
NOW = datetime(2026, 11, 24, 12, 30, tzinfo=Q.IST)          # "today" for the query tests
COLLECTED_AT = datetime(2026, 11, 24, 7, 0, tzinfo=timezone.utc)


def item(title, link, desc, pub):
    return f"<item><title>{title}</title><link>{link}</link><description>{desc}</description><pubDate>{pub}</pubDate></item>"


ONLINE = feed_doc(
    item("Alpha Industries Limited", "https://nsearchives.nseindia.com/corporate/ALPHA_24112026094702.pdf",
         "Alpha Industries Limited has informed the Exchange about Updates |SUBJECT: Updates", "24-Nov-2026 09:47:02"),
    item("Beta Mutual Fund - Scheme A", "", "NAV is Rs. 10.1 |SUBJECT: Declaration of NAV", "24-Nov-2026 09:40:00"),
    item("Gamma &lt;Labs&gt; Limited", "https://nsearchives.nseindia.com/corporate/GAMMA_24112026110500.pdf",
         "Gamma &lt;script&gt;alert(1)&lt;/script&gt; has informed the Exchange |SUBJECT: Outcome of Board Meeting",
         "24-Nov-2026 11:05:00"),
    built="24-Nov-2026 11:06:00")
BOARD = feed_doc(
    item("Delta Limited", "https://nsearchives.nseindia.com/corporate/xbrl/DELTA_1.xml",
         "To consider Fund Raising |Meeting Date: 26-Nov-2026", "24-Nov-2026 10:15:00"),
    item("Delta Limited", "https://nsearchives.nseindia.com/corporate/xbrl/DELTA_2.xml",
         "Board Meeting Intimation |Meeting Date: 26-Nov-2026", "24-Nov-2026 10:16:00"),
    built="24-Nov-2026 10:20:00")


@pytest.fixture
def db(tmp_path):
    """The real corporate-action history (182-187, 466-472) migrated to v3, the live build, plus a few
    company filings, a fund NAV notice and two board-meeting intimations for the same meeting."""
    path = make_legacy_db(tmp_path / "v.db")
    migrate_database(path, tmp_path / "b")
    repo = open_repo(path)
    collect(repo, "build3", build_time("build3"))
    collect(repo, ONLINE, COLLECTED_AT, feed="Online_announcements")
    collect(repo, BOARD, COLLECTED_AT, feed="Board_Meetings")
    repo.conn.close()
    return path


@pytest.fixture
def conn(db):
    c = Q.open_readonly(db)
    yield c
    c.close()


# ---------------------------------------------------------------- access
def test_refuses_missing_or_old_databases(tmp_path):
    with pytest.raises(Q.ViewerError, match="not found"):
        Q.open_readonly(tmp_path / "nope.db")
    old = make_legacy_db(tmp_path / "old.db")                                   # still schema v2
    with pytest.raises(Q.ViewerError, match="schema v2"):
        Q.open_readonly(old)
    assert not (tmp_path / "nope.db").exists()


def test_connection_cannot_write(conn):
    with pytest.raises(sqlite3.OperationalError, match="readonly"):
        conn.execute("DELETE FROM fetch_log")


# ---------------------------------------------------------------- queries
def test_summary_and_corporate_actions(conn):
    s = Q.summary(conn)
    assert (s["announcements"], s["corporate_actions"], s["historical_copies"], s["schema"]) == (18, 13, 6, 3)
    rows = {r["id"]: r for r in Q.corporate_actions(conn)}
    assert rows[472]["status"] == "historical copy of #183" and rows[472]["copy_of"] == 183
    assert rows[183]["status"] == "event record" and rows[183]["identity"] == "content key (algorithm 2)"
    assert rows[472]["identity"] == "exact item only (algorithm 1)"
    assert rows[183]["timestamps_seen"] == "23-Nov-2026 10:11:55 | 23-Nov-2026 06:11:49"
    assert rows[469]["purpose"].startswith("FACE VALUE SPLIT") and rows[469]["ex_date_parsed"] == date(2026, 12, 10)
    assert (rows[182]["kinds"], rows[183]["kinds"], rows[186]["kinds"]) == (["Split"], ["Dividend"], ["Buyback"])
    assert sum(r["status"] == "event record" for r in rows.values()) == 7


@pytest.mark.parametrize("purpose, kinds", [
    ("INTERIM DIVIDEND - RS 1.25 PER SHARE", ["Dividend"]),
    ("FACE VALUE SPLIT (SUB-DIVISION) - FROM RS 10/- PER SHARE TO RS 2/- PER SHARE", ["Split"]),
    ("BONUS 1:1", ["Bonus"]), ("BUY BACK", ["Buyback"]), ("RIGHTS 1:5 @ PREMIUM RS 10/-", ["Rights"]),
    ("FINAL DIVIDEND AND BONUS 1:2", ["Dividend", "Bonus"]), ("ANNUAL GENERAL MEETING", ["Other"]), (None, ["Other"])])
def test_action_kinds(purpose, kinds):
    assert Q.action_kinds(purpose) == kinds


def test_nse_dates():
    assert Q.parse_nse_date("23-Dec-2026") == date(2026, 12, 23)
    assert Q.parse_nse_date("-") is None and Q.parse_nse_date("") is None and Q.parse_nse_date("2026-12-23") is None


def test_desk_counts_use_nse_time_and_skip_feed_rebuild_times(conn):
    assert Q.desk_numbers(conn, NOW) == {"company_today": 4, "routine_today": 1}
    hours = {h["hour"]: h["filings"] for h in Q.hourly_counts(conn, NOW)}
    assert len(hours) == 24 and {h: n for h, n in hours.items() if n} == {9: 1, 10: 2, 11: 1}
    top, rest_subjects, rest_filings = Q.subject_counts(conn, NOW)
    assert top == [{"subject": "Board meeting intimation", "filings": 2},
                   {"subject": "Outcome of Board Meeting", "filings": 1}, {"subject": "Updates", "filings": 1}]
    assert (rest_subjects, rest_filings) == (0, 0)
    assert Q.desk_numbers(conn, NOW + timedelta(days=1)) == {"company_today": 0, "routine_today": 0}


def test_latest_filings_newest_nse_time_first_without_nav_or_corporate_actions(conn):
    rows = Q.latest_filings(conn)
    assert [(r["company_name_clean"], r["published_at_raw"]) for r in rows] == [
        ("Gamma <Labs> Limited", "24-Nov-2026 11:05:00"), ("Delta Limited", "24-Nov-2026 10:16:00"),
        ("Delta Limited", "24-Nov-2026 10:15:00"), ("Alpha Industries Limited", "24-Nov-2026 09:47:02")]


def test_upcoming_board_meetings_and_ex_dates(conn):
    events = Q.upcoming(conn, NOW, days=30)
    assert [(e["date"].isoformat(), e["type"], e["company"]) for e in events] == [
        ("2026-11-25", "Ex-date", "Vraj Iron and Steel Limited"),
        ("2026-11-25", "Ex-date", "Zee Entertainment Enterprises Limited"),
        ("2026-11-26", "Board meeting", "Delta Limited"), ("2026-11-26", "Board meeting", "Delta Limited"),
        ("2026-11-27", "Ex-date", "Fusion CX Limited"), ("2026-11-27", "Ex-date", "VARVEE GLOBAL LIMITED"),
        ("2026-11-30", "Ex-date", "Interarch Building Solutions Limited"),
        ("2026-12-10", "Ex-date", "S. P. Apparels Limited")]
    assert all(e["id"] not in (466, 467, 468, 470, 471, 472) for e in events)        # copies never listed
    assert [e["company"] for e in Q.upcoming(conn, NOW, days=1)] == ["Vraj Iron and Steel Limited",
                                                                     "Zee Entertainment Enterprises Limited"]


def test_filters_counts_and_hidden_nav(conn):
    assert [r["company_name_clean"] for r in Q.announcements(conn, search="Apparels")] == ["S. P. Apparels Limited"]
    online = dict(feeds=["Online_announcements"])
    assert Q.count_announcements(conn, **online) == 3
    assert Q.count_announcements(conn, hide_routine=True, **online) == 2
    assert Q.count_announcements(conn, since=NOW, **online) == 0
    assert Q.count_announcements(conn, since=Q.start_of_day(NOW), **online) == 3
    assert Q.categories(conn) == ["Declaration of NAV", "Outcome of Board Meeting", "Updates"]


def test_detail_shows_copies_variants_and_timestamp_meaning(conn):
    d = Q.announcement_detail(conn, 183)
    assert d["historical_copies"] == [472] and d["historical_copy_of"] is None
    assert [v["published_at_raw"] for v in d["variants"]] == ["23-Nov-2026 10:11:55", "23-Nov-2026 06:11:49"]
    assert d["pubdate_semantics"]["pubdate_semantics"] == "feed_generation"
    assert Q.announcement_detail(conn, 472)["historical_copy_of"] == 183
    assert Q.announcement_detail(conn, 99999) is None


def test_last_filing_day_skips_nav_notices_and_feed_rebuild_times(conn):
    assert Q.last_filing_day(conn, NOW) is None                  # only rebuild-time (corporate action) items before
    assert Q.last_filing_day(conn, NOW + timedelta(days=1)) == date(2026, 11, 24)
    assert Q.last_filing_day(conn, NOW + timedelta(days=9)) == date(2026, 11, 24)


def test_collection_days_and_gaps(conn):
    days = Q.collection_days(conn, NOW, days=30)
    assert len(days) == 30 and days[-1] == {"day": date(2026, 11, 24), "runs": 1} and days[-2]["runs"] >= 1
    assert [g["hours"] for g in Q.collection_gaps(conn)] == [1.0, 22.8, 1.6]      # last: build3 -> fixture filings


# ---------------------------------------------------------------- HTML safety and formatting
@pytest.mark.parametrize("url, ok", [
    ("https://nsearchives.nseindia.in/corporate/x.pdf", True), ("http://x/y.pdf", False),
    ("javascript:alert(1)", False), ("https://x/a b", False), ('https://x/"onmouseover=1', False),
    ("", False), (None, False)])
def test_only_plain_https_links_are_clickable(url, ok):
    assert (ui.safe_url(url) is not None) is ok


def test_nse_text_is_escaped_everywhere(conn):
    page = ui.filing_rows(Q.latest_filings(conn), NOW)
    assert "Gamma &lt;Labs&gt; Limited" in page and "&lt;script&gt;alert(1)&lt;/script&gt;" in page
    assert "<script" not in page and "<Labs>" not in page
    assert page.count("<details") == 4 and 'target="_blank" rel="noopener noreferrer"' in page
    tiles = ui.kpis([("<b>label</b>", "<i>1</i>", "foot")])
    assert "&lt;b&gt;label&lt;/b&gt;" in tiles and "&lt;i&gt;1&lt;/i&gt;" in tiles


def test_agenda_groups_filings_for_the_same_meeting(conn):
    html = ui.agenda(Q.upcoming(conn, NOW, days=30), NOW.date())
    assert html.count("Delta Limited") == 1 and "2 filings" in html
    assert "To consider Fund Raising · Board Meeting Intimation" in html
    assert "Tomorrow" in html and "In 16 days" in html
    assert "Nothing scheduled" in ui.agenda([], NOW.date())


def test_detail_html_marks_historical_copies(conn):
    copy = ui.filing_detail_html(Q.announcement_detail(conn, 472), NOW)
    assert "Historical copy" in copy and "#183" in copy
    owner = ui.filing_detail_html(Q.announcement_detail(conn, 183), NOW)
    assert "#472" in owner and "2 forms seen" in owner and "rebuilt" in owner


def test_formatting_helpers():
    today = date(2026, 11, 24)
    assert [ui.relative_day(today + timedelta(days=n), today) for n in (0, 1, -1, 5, -3)] == [
        "Today", "Tomorrow", "Yesterday", "In 5 days", "3 days ago"]
    assert ui.short_when("2026-11-24T09:47:02+05:30", NOW) == "09:47"
    assert ui.short_when("2026-11-23T09:47:02+05:30", NOW) == "Yesterday"
    assert ui.short_when("2026-11-02T09:47:02+05:30", NOW) == "2 Nov"
    assert ui.short_when("2025-11-02T09:47:02+05:30", NOW) == "2 Nov 2025"
    assert ui.full_when("2026-11-24T06:00:00+00:00") == "24 Nov 2026, 11:30:00 IST"
    assert ui.when_label("2026-11-24T09:47:02+05:30", NOW) == "09:47"
    assert ui.when_label("2026-11-23T16:48:00+05:30", NOW) == "Yesterday, 16:48"
    assert ui.time_cell("2026-11-24T09:47:02+05:30", NOW) == '<span class="ciq-time">09:47</span>'
    assert ui.time_cell("2026-11-02T09:47:02+05:30", NOW) == '<span class="ciq-time">09:47<small>2 Nov</small></span>'
    assert ui.ago(NOW - timedelta(minutes=5), NOW) == "5 min ago" and ui.ago(None, NOW) == "never"
    assert ui.ago(NOW - timedelta(days=19), NOW) == "19 days ago"
    assert ui.sync_level(NOW - timedelta(minutes=10), NOW) == "good"
    assert ui.sync_level(NOW - timedelta(hours=3), NOW) == "warn"
    assert ui.sync_level(NOW - timedelta(days=2), NOW) == "critical" and ui.sync_level(None, NOW) == "critical"


def test_every_icon_has_a_css_mask_and_coverage_has_one_cell_per_day(conn):
    css = ui._icon_css()
    assert all(f".ciq-ico-{name}{{" in css for name in ui.ICONS)
    strip = ui.coverage(Q.collection_days(conn, NOW, days=30))
    assert strip.count('class="ciq-cell l') == 30 + 5                                  # days + legend


# ---------------------------------------------------------------- pages (headless)
PAGES = [("views/today.py", "Today on NSE"), ("views/filings.py", "Filings"),
         ("views/corporate_actions.py", "Corporate actions"), ("views/data_status.py", "Data status"),
         ("views/ipos.py", "IPOs"), ("views/labelling.py", "Label filings"),
         ("views/ai_review.py", "Review AI suggestions")]
VIEWS = Path(APP).parent / "views"


def test_sidebar_sections_match_the_pages_and_fit_on_one_line():
    files = [f for items in ui.SECTIONS.values() for f, *_ in items]
    assert sorted(files) == sorted(p.name for p in VIEWS.glob("*.py")) == sorted(Path(p).name for p, _ in PAGES)
    for items in ui.SECTIONS.values():
        for _, label, icon_name, about in items:
            assert icon_name.startswith(":material/") and len(about) <= 30, about       # one line at 276px


def test_sync_card_states():
    assert "Never synced" in ui.sync_card(None, 0, 0, NOW)
    ok = ui.sync_card(NOW - timedelta(minutes=5), 4, 4, NOW)
    assert "ciq-good" in ok and "5 min ago" in ok and "Last run 12:25 IST" in ok and "4 of 4 feeds current" in ok
    old = ui.sync_card(NOW - timedelta(days=3), 3, 4, NOW)
    assert "ciq-critical" in old and "21 Nov, 12:30 IST" in old and "3 of 4 feeds current" in old


@pytest.fixture(autouse=True)
def no_real_ipo_database(tmp_path, monkeypatch):
    """No test here may open the real data/ipo.db, data/labels.db or data/ai_predictions.db: those pages get
    paths that do not exist."""
    monkeypatch.setenv("CATALYSTIQ_IPO_DB", str(tmp_path / "no_such_ipo.db"))
    monkeypatch.setenv("CATALYSTIQ_LABELS_DB", str(tmp_path / "no_such_labels.db"))
    monkeypatch.setenv("CATALYSTIQ_LABELS_V2_DB", str(tmp_path / "no_such_labels_v2.db"))
    monkeypatch.setenv("CATALYSTIQ_AI_DB", str(tmp_path / "no_such_ai_predictions.db"))


def open_page(page: str):
    from streamlit.testing.v1 import AppTest
    at = AppTest.from_file(APP, default_timeout=60).run()
    return at.switch_page(page).run()


# AppTest names charts and tables differently across Streamlit releases, so match every name.
CHARTS = ("vega_lite_chart", "arrow_vega_lite_chart", "arrow_area_chart", "arrow_bar_chart", "arrow_line_chart")
TABLES = ("dataframe", "arrow_data_frame")


def elements(at, names) -> list:
    return [element for name in names for element in at.main.get(name)]


def heading(at) -> str:
    body = next(h.proto.body for h in at.main.get("html") if 'aria-level="1"' in h.proto.body)
    return body.split('aria-level="1">')[1].split("<")[0]


def sidebar_text(at) -> str:
    return " ".join(h.proto.body for h in at.sidebar.get("html"))


@pytest.mark.parametrize("page, title", PAGES)
def test_every_page_renders_without_error_and_changes_nothing(db, monkeypatch, page, title):
    monkeypatch.setenv("CATALYSTIQ_DB", str(db))
    before = database_fingerprint(db)
    at = open_page(page)
    assert not at.exception, at.exception
    assert heading(at) == title
    nav = sidebar_text(at)
    assert all(ui.esc(about) in nav for items in ui.SECTIONS.values() for *_, about in items) and "Synced" in nav
    assert database_fingerprint(db) == before


def test_today_falls_back_to_the_last_day_with_filings(db, monkeypatch):
    monkeypatch.setenv("CATALYSTIQ_DB", str(db))
    at = open_page("views/today.py")                       # the fixture's filings are on 24 Nov 2026, not today
    assert not at.exception, at.exception
    page = " ".join(h.proto.body for h in at.main.get("html"))
    assert "No company filings yet today." in page and "Tuesday, 24 Nov" in page
    assert "Tue 24 Nov · NSE time · <b>4</b> filings" in page
    assert len(elements(at, CHARTS)) == 2


def test_corporate_action_details_open_without_error(db, monkeypatch):
    monkeypatch.setenv("CATALYSTIQ_DB", str(db))
    at = open_page("views/corporate_actions.py")
    buttons = [b for b in at.button if (b.key or "").startswith("ca-open-")]
    assert len(buttons) == 7                                                       # event records only
    buttons[0].click().run()
    assert not at.exception, at.exception


@pytest.mark.parametrize("make, title", [(lambda p: p / "missing.db", "No data yet"),
                                         (lambda p: make_legacy_db(p / "old.db"), "Database needs an upgrade")])
def test_helpful_screen_when_the_database_is_missing_or_old(tmp_path, monkeypatch, make, title):
    monkeypatch.setenv("CATALYSTIQ_DB", str(make(tmp_path)))
    at = open_page("views/today.py")
    assert not at.exception and heading(at) == title
    assert "Never synced" in sidebar_text(at)


# ---------------------------------------------------------------- launcher
def test_launcher_defaults_and_streamlit_arguments():
    args = launcher.parse([])
    assert (args.port, args.db, args.no_browser) == (8501, None, False)
    argv = launcher.build_argv(launcher.parse(["--port", "8600", "--no-browser"]))
    assert argv[:3] == ["streamlit", "run", APP] and argv[3:] == [
        "--server.port", "8600", "--server.headless", "true"]


def test_launcher_runs_from_project_root_with_chosen_database(tmp_path, monkeypatch):
    import streamlit.web.cli as stcli
    seen = {}

    def fake_main():
        seen.update(argv=list(sys.argv), cwd=os.getcwd(), db=os.environ.get("CATALYSTIQ_DB"))
        return 0

    monkeypatch.setattr(stcli, "main", fake_main)
    monkeypatch.setattr(sys, "argv", ["python3"])
    monkeypatch.delenv("CATALYSTIQ_DB", raising=False)
    monkeypatch.chdir(tmp_path)
    assert launcher.main(["--db", str(tmp_path / "x.db")]) == 0
    assert seen["cwd"] == str(launcher.ROOT) and (launcher.ROOT / ".streamlit" / "config.toml").exists()
    assert seen["db"] == str((tmp_path / "x.db").resolve()) and seen["argv"][1:3] == ["run", APP]
