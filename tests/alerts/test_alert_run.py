"""One run after another: each alert reaches each place once, whatever fails in between."""
from __future__ import annotations

import hashlib
from datetime import datetime, timedelta

import pytest

from catalystiq.alerts import holdings as H
from catalystiq.alerts import run as RUN
from catalystiq.alerts import store as ST
from catalystiq.alerts.rules import Alert
from catalystiq.viewer import queries as Q

from .conftest import INFY, LIST, NOW, FakeChannel, notices_feed

FALL = "GOLDBEES is 11.0% below your buy price"
FILED = "Infosys filed with NSE: Orders"


def run(*args):
    """One check about your holdings: BSE's feed is there, with no IPO in it."""
    return RUN.run(*args, notices_feed)


@pytest.fixture
def filled(main_db, paths):
    main_db.nav("89", NOW - timedelta(days=1))
    main_db.file(INFY, "Infosys Limited has informed the Exchange about a large order |SUBJECT: Orders",
                 at=NOW - timedelta(hours=2))
    return paths


def test_each_alert_is_sent_once_and_the_main_database_is_only_read(filled):
    def sha():
        return hashlib.sha256(filled[0].read_bytes()).hexdigest()
    before, mac = sha(), FakeChannel()
    first = run(*filled, [mac], NOW)
    assert (first.found, first.sent, first.problems) == (2, {"mac": 2}, [])
    assert mac.got == [FALL, FILED]                                             # falls first
    again = run(*filled, [mac], NOW + timedelta(minutes=15))
    assert (again.found, again.sent) == (0, {}) and len(mac.got) == 2
    assert sha() == before


def test_a_failed_phone_message_is_tried_again_without_repeating_the_mac(filled):
    mac, phone = FakeChannel(), FakeChannel("telegram", down=True)
    first = run(*filled, [phone, mac], NOW)
    assert first.sent == {"mac": 2} and first.problems == ["telegram is down"]
    phone.down = False
    second = run(*filled, [phone, mac], NOW + timedelta(minutes=15))
    assert second.sent == {"telegram": 2} and phone.got == mac.got == [FALL, FILED]


def test_a_phone_set_up_later_gets_only_recent_alerts(main_db, filled):
    run(*filled, [FakeChannel()], NOW)
    later = NOW + timedelta(days=5)
    main_db.nav("79", later - timedelta(days=1))
    phone = FakeChannel("telegram")
    run(*filled, [FakeChannel(), phone], later)
    assert phone.got == ["GOLDBEES is 21.0% below your buy price", "GOLDBEES fell 11.2% since 21 Dec"]


def test_a_new_average_price_starts_the_steps_again(filled):
    mac = FakeChannel()
    run(*filled, [mac], NOW)
    filled[2].write_text(LIST.replace("fund,10,100", "fund,20,105"), encoding="utf-8")
    run(*filled, [mac], NOW + timedelta(minutes=15))
    assert mac.got[2:] == ["GOLDBEES is 15.2% below your buy price"]


def test_a_mistake_in_the_list_is_told_once_a_day(filled):
    mac = FakeChannel()
    filled[2].write_text(LIST.replace("fund,10,100", "fund,ten,100"), encoding="utf-8")
    for at in (NOW, NOW + timedelta(minutes=15), NOW + timedelta(days=1)):
        with pytest.raises(H.HoldingsError):
            run(*filled, [mac], at)
    assert mac.got == ["Alerts for your holdings are off"] * 2


def test_a_missing_main_database_is_told_too(tmp_path, paths):
    mac = FakeChannel()
    with pytest.raises(Q.ViewerError):
        run(tmp_path / "gone.db", *paths[1:], [mac], NOW)
    assert mac.got == ["Alerts for your holdings are off"] and not (tmp_path / "gone.db").exists()


def test_a_fund_that_is_not_found_is_told_once(paths):
    mac = FakeChannel()
    for minutes in (0, 15):
        run(*paths, [mac], NOW + timedelta(minutes=minutes))
    assert mac.got == ["No value found for GOLDBEES"]


def test_a_dry_run_leaves_no_trace(filled):
    assert [a.title for a in RUN.preview(*filled, NOW)] == [FALL, FILED]
    assert not filled[1].exists()
    run(*filled, [FakeChannel()], NOW)
    before = filled[1].read_bytes()
    assert RUN.preview(*filled, NOW) == [] and filled[1].read_bytes() == before


# ---------------------------------------------------------------- the alerts database
def test_refuses_another_database_and_leaves_it_untouched(main_db, tmp_path):
    not_a_db = tmp_path / "notes.txt"
    not_a_db.write_text("hello " * 500)
    for path in (main_db.path, not_a_db):
        before = path.read_bytes()
        with pytest.raises(ST.StoreError, match="left untouched"):
            ST.connect(path)
        assert path.read_bytes() == before


def test_alerts_and_steps_are_saved_together_or_not_at_all(tmp_path):
    conn = ST.connect(tmp_path / "alerts.db")
    with pytest.raises(Exception):
        ST.save(conn, [Alert("a", "t", "b")], {"gold": (None, None)}, NOW)       # a step may not be empty
    assert ST.latest(conn) == []
    assert ST.save(conn, [Alert("a", "t", "b"), Alert("a", "t", "b")], {}, NOW) == 1
    assert ST.unsent(conn, "mac", datetime(2026, 1, 1, tzinfo=Q.IST))[0][1] == Alert("a", "t", "b")
    conn.close()
