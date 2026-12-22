"""Fund values and filings, read from the main database."""
from __future__ import annotations

from datetime import date, datetime, timedelta
from decimal import Decimal

import pytest

from catalystiq.alerts import sources as S
from catalystiq.viewer import queries as Q

from .conftest import GOLD, INFY, NOW


@pytest.fixture
def conn(main_db):
    opened = []

    def open_it():
        opened.append(Q.open_readonly(main_db.path))
        return opened[-1]
    yield open_it
    for c in opened:
        c.close()


# Real wordings, one per shape seen in 3,395 notices (12 to 22 Dec 2026).
@pytest.mark.parametrize("text, day, value", [
    ("GOLDBEES   : Nippon Life India Asset Management Limited has informed the Exchange that the Net Asset Value (per "
     "unit) of R*Shares Gold BeES as on December 21, 2026 is Rs. 102.4288. |SUBJECT: Declaration of NAV",
     date(2026, 12, 21), "102.4288"),
    ("HDFC Asset Management Company Limited has informed the Exchange that the Net Asset Value (per unit) of HDFC "
     "Mutual Fund - HDFC Silver ETF as on December 1, 2026 is Rs. 145.68. |SUBJECT: Declaration of NAV",
     date(2026, 12, 1), "145.68"),
    ("the Net Asset Value (per unit) of X ETF as on December 11, 2026 is Rs. 1,436.3464. |SUBJECT: Declaration of NAV",
     date(2026, 12, 11), "1436.3464"),
])
def test_reads_a_nav_notice(text, day, value):
    assert S.parse_nav(text) == S.UnitValue(day, Decimal(value))


@pytest.mark.parametrize("text", [None, "", "NAV is Rs. 37.3448. |SUBJECT: Declaration of NAV",
                                  "as on Decembre 21, 2026 is Rs. 5", "as on December 41, 2026 is Rs. 5",
                                  "as on December 21, 2026 is Rs. 0"])
def test_any_other_wording_gives_nothing(text):
    assert S.parse_nav(text) is None


def test_fund_values_are_in_order_and_a_corrected_day_counts_once(main_db, conn):
    monday = datetime(2026, 12, 14, 9, tzinfo=Q.IST)
    main_db.nav("101.0", monday + timedelta(days=1))
    main_db.nav("100.0", monday, at=monday + timedelta(days=2))                  # filed late
    main_db.nav("99.5", monday, at=monday + timedelta(days=3))                   # and then corrected
    main_db.nav("7.0", monday, fund="Some Other ETF")
    assert S.fund_values(conn(), [GOLD]) == [S.UnitValue(date(2026, 12, 14), Decimal("99.5")),
                                            S.UnitValue(date(2026, 12, 15), Decimal("101.0"))]
    assert S.fund_values(conn(), []) == []


def test_names_that_differ_only_in_case_are_one_company(main_db, conn):
    main_db.file("Bank Of Baroda", "first |SUBJECT: Updates")
    main_db.file("Bank of Baroda", "second |SUBJECT: Updates")
    names = S.names_in_use(conn())["bank of baroda"]
    assert names == ["Bank Of Baroda", "Bank of Baroda"]
    assert [f.text for f in S.filings_since(conn(), names, NOW - timedelta(days=1))] == ["first", "second"]


def test_filings_leave_out_nav_notices_old_ones_and_nses_opening_words(main_db, conn):
    main_db.file(INFY, "Infosys Limited has informed the Exchange about an old thing |SUBJECT: Updates",
                 at=NOW - timedelta(days=9))
    main_db.file(INFY, "NAV |SUBJECT: Declaration of NAV")
    main_db.file(INFY, "Infosys Limited has informed the Exchange regarding a large order |SUBJECT: Orders",
                 link="http://not-secure.example/x.pdf")
    [filing] = S.filings_since(conn(), [INFY], NOW - timedelta(days=7))
    assert (filing.subject, filing.text, filing.link) == ("Orders", "a large order", None)


def test_other_feeds_are_described_by_their_fields(main_db, conn):
    main_db.file(f"{INFY} - Ex-Date: 24-Dec-2026", "SERIES:EQ |PURPOSE:BONUS 2:1 |FACE VALUE:2 "
                 "|RECORD DATE:24-Dec-2026 |BOOK CLOSURE START DATE:-", feed="Corporate_action")
    main_db.file(INFY, "Financial Results |Meeting Date: 02-Feb-2027", feed="Board_Meetings")
    action, meeting = S.filings_since(conn(), [INFY], NOW - timedelta(days=7))
    assert (action.subject, action.text) == ("Corporate action",
                                             "Ex-Date: 24-Dec-2026. PURPOSE: BONUS 2:1. RECORD DATE: 24-Dec-2026")
    assert (meeting.subject, meeting.text) == ("Board meeting intimation",
                                               "Financial Results. Meeting Date: 02-Feb-2027")


def test_suggests_names_nse_uses(main_db, conn):
    for name in ("Nippon India Mutual Fund - Nippon India Silver ETF", GOLD, "Utkarsh Small Finance Bank Limited",
                 "Equitas Small Finance Bank Limited", INFY):
        main_db.file(name, "x |SUBJECT: Updates")
    names = S.names_in_use(conn())
    assert S.similar_names(names, "Nippon Silver ETF") == ["Nippon India Mutual Fund - Nippon India Silver ETF"]
    assert S.similar_names(names, "Utkrsh Small Finance Bank")[0] == "Utkarsh Small Finance Bank Limited"
    assert S.similar_names(names, "Nonesuch Limited") == []                     # "Limited" alone is no resemblance
