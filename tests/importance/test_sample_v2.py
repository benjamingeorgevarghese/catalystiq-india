"""sample-v2: new filings only (21-27 Dec 2026), its own labels file, guide-v2; sample-v1 frozen."""
from datetime import date, datetime, timezone
from pathlib import Path

import pytest

from catalystiq.database import AnnouncementRepository, create_database
from catalystiq.importance import __main__ as CLI
from catalystiq.importance import annotate as A
from catalystiq.importance import labels as L
from catalystiq.importance import predictions as P
from catalystiq.importance import sample as S
from tests.identity_helpers import collect, feed_doc

APP = str(Path(__file__).resolve().parents[2] / "catalystiq" / "viewer" / "app.py")
DAYS = ["19-Dec-2026", "20-Dec-2026", "21-Dec-2026", "24-Dec-2026", "27-Dec-2026", "28-Dec-2026"]


@pytest.fixture
def dated_main_db(tmp_path):
    """20 company filings on each of six days around sample-v2's window (21-27 Dec)."""
    path = tmp_path / "main_dated.db"
    conn = create_database(str(path))
    repo = AnnouncementRepository(conn)
    items = []
    for d, day in enumerate(DAYS):
        for i in range(20):
            n = d * 100 + i
            items.append(f"<item><title>Firm {n} Limited</title><link>https://nsearchives.nseindia.com/c/{n}.pdf</link>"
                         f"<description>Firm {n} Limited has informed the Exchange about item {n} |SUBJECT: "
                         f"{['Updates', 'Acquisition', 'Trading Window', 'Credit Rating'][i % 4]}</description>"
                         f"<pubDate>{day} 10:{i:02d}:00</pubDate></item>")
    collect(repo, feed_doc(*items, built="28-Dec-2026 11:00:00"), datetime(2026, 12, 28, 6, tzinfo=timezone.utc),
            feed="Online_announcements")
    conn.close()
    return path


def draw_v2(main_db, on=date(2026, 12, 28), **opts):
    main = S.open_main_readonly(main_db)
    conn = L.connect(L.labels_db_path("sample-v2"), create=True)
    try:
        return S.draw_sample(main, conn, version="sample-v2", on=on, random_size=20, spread_size=10, **opts), conn
    finally:
        main.close()


def test_each_sample_has_its_own_file_and_the_current_one_is_sample_v2(monkeypatch):
    monkeypatch.delenv("CATALYSTIQ_LABELS_DB")
    monkeypatch.delenv("CATALYSTIQ_LABELS_V2_DB")
    monkeypatch.setattr(L, "CURRENT_SAMPLE", "sample-v2")
    assert L.labels_db_path("sample-v1") == L.DEFAULT_PATH and L.DEFAULT_PATH.parts[-2:] == ("data", "labels.db")
    assert L.labels_db_path().parts[-2:] == ("data", "labels_v2.db") == L.labels_db_path("sample-v2").parts[-2:]
    assert L.SAMPLES["sample-v2"].guide == "guide-v2" and L.SAMPLES["sample-v1"].guide == "guide-v1"


def test_the_real_settings_freeze_sample_v1_and_make_sample_v2_current():
    import subprocess
    import sys
    out = subprocess.run([sys.executable, "-c", "from catalystiq.importance import labels as L; "
                          "s = L.SAMPLES['sample-v2']; print(L.CURRENT_SAMPLE, sorted(L.FROZEN_SAMPLES), s.first_day, "
                          "s.last_day)"], capture_output=True, text=True, check=True).stdout.split()
    assert out == ["sample-v2", "['sample-v1']", "2026-12-21", "2026-12-27"]


def test_sample_v2_waits_until_its_days_are_over(dated_main_db):
    with pytest.raises(L.LabelsError, match="can be drawn from 2026-12-28"):
        draw_v2(dated_main_db, on=date(2026, 12, 27))


def test_sample_v2_holds_only_filings_published_21_to_27_december(dated_main_db):
    n, conn = draw_v2(dated_main_db)
    rows = L.sample_rows(conn)
    assert n == 30 == len(rows)
    assert {r["sample_version"] for r in rows} == {"sample-v2"}
    assert all("2026-12-21" <= r["published_at"][:10] <= "2026-12-27" for r in rows)
    assert {r["published_at"][:10] for r in rows} <= {"2026-12-21", "2026-12-24", "2026-12-27"}
    assert {r["split"] for r in rows} == {"practice", "test"}
    L.record_label(conn, rows[0]["announcement_id"], "medium")
    assert conn.execute("SELECT guide_version FROM labels").fetchone()[0] == "guide-v2"
    conn.close()


def test_sample_v2_is_drawn_with_its_own_seed(dated_main_db):
    main = S.open_main_readonly(dated_main_db)
    pool = S.candidates(main, "2026-12-21", "2026-12-27")
    main.close()
    _, conn = draw_v2(dated_main_db)
    got = [r["announcement_id"] for r in L.sample_rows(conn)]
    conn.close()
    want = [r["id"] for r in S.choose(pool, seed=L.SAMPLES["sample-v2"].seed, random_size=20, spread_size=10)]
    assert got == want and L.SAMPLES["sample-v2"].seed != L.SAMPLES["sample-v1"].seed


def test_a_frozen_sample_takes_no_new_labels(main_db, monkeypatch):
    main = S.open_main_readonly(main_db)
    conn = L.connect(create=True)
    S.draw_sample(main, conn, random_size=3, spread_size=3)
    main.close()
    first = L.sample_rows(conn)[0]["announcement_id"]
    L.record_label(conn, first, "low")
    monkeypatch.setattr(L, "FROZEN_SAMPLES", frozenset({"sample-v1"}))
    with pytest.raises(L.FrozenSample, match="sample-v1 is frozen"):
        L.record_label(conn, first, "high")
    assert L.current_labels(conn) == {first: "low"}
    conn.close()


def test_runs_on_sample_v2_record_guide_v2():
    class Info:
        provider, name, digest, runtime_version, settings = "ollama", "m", "d", "0", {}
    assert A.run_identity(Info, "practice", "sample-v2")["guide_version"] == "guide-v2"
    assert A.run_identity(Info, "practice", "sample-v1")["guide_version"] == "guide-v1"


def test_a_check_records_the_guide_it_was_made_under(tmp_path):
    conn = P.connect(tmp_path / "ai.db", create=True)
    P.record_review(conn, 5, "low", None, guide_version="guide-v2")
    assert conn.execute("SELECT guide_version FROM reviews").fetchone()[0] == "guide-v2"
    conn.close()


def test_cli_draws_sample_v2_only_when_ready(dated_main_db, monkeypatch, capsys):
    monkeypatch.setattr(S, "today", lambda: date(2026, 12, 22))
    assert CLI.main(["--db", str(dated_main_db), "--sample", "sample-v2", "sample"]) == 1
    assert "can be drawn from 2026-12-28" in capsys.readouterr().err
    monkeypatch.setattr(S, "today", lambda: date(2026, 12, 28))
    assert CLI.main(["--db", str(dated_main_db), "--sample", "sample-v2", "sample"]) == 0
    assert "(sample-v2)" in capsys.readouterr().out
    conn = L.connect(L.labels_db_path("sample-v2"))
    assert {r["sample_version"] for r in L.sample_rows(conn)} == {"sample-v2"}
    conn.close()


# ---------------------------------------------------------------- the Label filings page
def open_labelling(main_db, monkeypatch):
    from streamlit.testing.v1 import AppTest
    monkeypatch.setenv("CATALYSTIQ_DB", str(main_db))
    monkeypatch.setenv("CATALYSTIQ_IPO_DB", str(Path(main_db).with_name("no_ipo.db")))
    at = AppTest.from_file(APP, default_timeout=60).run()
    return at.switch_page("views/labelling.py").run()


def html(at):
    return " ".join(h.proto.body for h in at.main.get("html"))


def test_page_offers_sample_v2_with_guide_v2_and_waits_for_its_days(dated_main_db, monkeypatch):
    monkeypatch.setattr(L, "CURRENT_SAMPLE", "sample-v2")
    monkeypatch.setattr(S, "today", lambda: date(2026, 12, 22))
    at = open_labelling(dated_main_db, monkeypatch)
    assert not at.exception, at.exception
    page = html(at)
    assert "Not yet." in page and "2026-12-28" in page and "data/labels_v2.db" in page
    draw = next(b for b in at.button if b.key == "lab-draw")
    assert draw.disabled
    assert not L.labels_db_path("sample-v2").exists()          # nothing created while waiting

    monkeypatch.setattr(S, "today", lambda: date(2026, 12, 28))
    at = at.run()
    next(b for b in at.button if b.key == "lab-draw").click().run()
    assert not at.exception, at.exception
    assert "Filing 1 of 60" in html(at)                         # 20 filings x 3 days in the window, all drawn
    guide = next(e for e in at.expander if "How to label" in e.label)
    assert "guide-v2" in guide.label
    assert "is never Can&#x27;t tell" in " ".join(h.proto.body for h in guide.get("html"))
    next(b for b in at.button if b.key == "lab-choice-medium").click().run()
    conn = L.connect(L.labels_db_path("sample-v2"))
    assert [tuple(r) for r in conn.execute("SELECT importance, guide_version FROM labels")] == [("medium", "guide-v2")]
    conn.close()


def test_page_shows_a_frozen_sample_read_only(main_db, monkeypatch):
    main = S.open_main_readonly(main_db)
    conn = L.connect(create=True)
    S.draw_sample(main, conn, random_size=3, spread_size=3)
    main.close()
    first = L.sample_rows(conn)[0]
    L.record_label(conn, first["announcement_id"], "high")
    conn.close()
    monkeypatch.setattr(L, "FROZEN_SAMPLES", frozenset({"sample-v1"}))
    at = open_labelling(main_db, monkeypatch)
    assert not at.exception, at.exception
    page = html(at)
    assert "sample-v1 is frozen." in page and "Your label: <b>High</b>" in page and "pick again" not in page
    keys = [b.key for b in at.button]
    assert not any(k.startswith("lab-choice-") for k in keys) and "lab-next" in keys
    assert not any(t.key == "lab-recheck" for t in at.toggle)
