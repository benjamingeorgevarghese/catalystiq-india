"""What is worth an alert, and what is not."""
from __future__ import annotations

from datetime import date, timedelta
from decimal import Decimal

import pytest

from catalystiq.alerts import rules as R
from catalystiq.alerts.holdings import Holding
from catalystiq.alerts.sources import Filing, UnitValue

GOLD = Holding("GOLDBEES", "Gold ETF", "fund", Decimal(10), Decimal(200))
START = date(2026, 12, 1)


def days(*values):
    return [UnitValue(START + timedelta(days=i), Decimal(str(v))) for i, v in enumerate(values)]


def told_over(values, buy=GOLD):
    """Titles sent as each value arrives, one run a day."""
    step, titles = 0, []
    for n in range(1, len(values) + 1):
        alert, step = R.below_buy_price(buy, values[:n], step)
        titles += [alert.title] if alert else []
    return titles


@pytest.mark.parametrize("amount, places, text", [
    ("0", 0, "₹0"), ("-4321.27", 0, "₹4,321"), ("98.7654", 2, "₹98.77"), ("123456", 0, "₹1,23,456"),
    ("12345678.5", 1, "₹1,23,45,678.5")])
def test_rupees_use_indian_grouping(amount, places, text):
    assert R.rupees(Decimal(amount), places) == text


@pytest.mark.parametrize("fall, step", [("-5", 0), ("9.99", 0), ("10", 10), ("34.2", 30), ("58.3", 50)])
def test_steps(fall, step):
    assert R.step_of(Decimal(fall)) == step


def test_a_slow_slide_is_told_once_at_each_step():
    slide = days(*range(199, 138, -1))                                    # half a percent a day: never a big day
    assert told_over(slide) == [f"GOLDBEES is {n}.0% below your buy price" for n in (10, 20, 30)]
    assert all(R.one_day_fall(GOLD, slide[:n], slide[n - 1].day) is None for n in range(1, len(slide)))


def test_the_first_alert_gives_todays_facts():
    alert, step = R.below_buy_price(GOLD, days(143.2109), 0)
    assert (alert.title, step) == ("GOLDBEES is 28.4% below your buy price", 20)
    assert alert.body == "Worth ₹143.21 a unit on 1 Dec; you paid ₹200.00. That is ₹568 down on 10 units."


def test_hovering_around_a_step_is_not_told_again_but_a_new_fall_is():
    first = "GOLDBEES is 10.5% below your buy price"
    assert told_over(days(179, 181, 179, 181, 179)) == [first]
    assert told_over(days(179, 195, 178)) == [first, "GOLDBEES is 11.0% below your buy price"]


def test_no_alert_above_the_buy_price():
    assert told_over(days(200, 210, 260, 205)) == []


def test_a_sharp_fall_between_two_values():
    alert = R.one_day_fall(GOLD, days(250, 242), START + timedelta(days=2))
    assert alert.title == "GOLDBEES fell 3.2% since 1 Dec"
    assert alert.body == "₹250.00 a unit on 1 Dec, ₹242.00 on 2 Dec."
    assert R.one_day_fall(GOLD, days(250, 243), START) is None            # 2.8%
    assert R.one_day_fall(GOLD, days(242, 250), START) is None            # a rise
    assert R.one_day_fall(GOLD, days(250), START) is None                 # nothing to compare with
    assert R.one_day_fall(GOLD, days(250, 242), START + timedelta(days=30)) is None        # old news


def test_a_unit_split_is_not_reported_as_a_plain_loss():
    values = days(200, 20)
    below, _ = R.below_buy_price(GOLD, values, 0)
    assert "usually a unit split" in below.body and "usually a unit split" in R.one_day_fall(GOLD, values, START).body
    assert "split" not in R.below_buy_price(GOLD, days(200, 150), 0)[0].body


def test_silence_is_reported():
    values = days(200)
    assert R.gone_quiet(GOLD, values, START + timedelta(days=6)) is None
    assert R.gone_quiet(GOLD, values, START + timedelta(days=7)).title == "No new value for GOLDBEES since 1 Dec"
    assert R.gone_quiet(GOLD, [], START).title == "No value found for GOLDBEES"


def test_a_long_filing_is_shortened_at_a_word():
    alert = R.new_filing(GOLD, Filing(7, "Updates", "word " * 100, "https://nsearchives.nseindia.com/x.pdf"))
    assert alert.key == "filing:7" and alert.title == "GOLDBEES filed with NSE: Updates"
    assert len(alert.body) <= R.BODY_LIMIT + 2 and alert.body.endswith("word …")
    assert R.new_filing(GOLD, Filing(8, "Updates", "", None)).body == "NSE gives no further text."
