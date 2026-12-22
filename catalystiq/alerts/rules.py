"""What is worth an alert. Pure functions: facts in, alerts out, nothing read or sent.

Funds   1. Each further 10% below your buy price, once per step. A slow slide is caught as surely as a crash.
        2. A fall of 3% or more from one official value to the next.
        3. No new value for more than 6 days, or never: the alerts above cannot work, so say so.
Every holding: each new filing, once.
"""
from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import date, timedelta
from decimal import Decimal

from .holdings import Holding
from .sources import Filing, UnitValue

STEP = 10             # percent below the buy price between two alerts
REARM = 5             # a step can alert again only after recovering this many points above it
DAY_FALL = 3          # percent, from one official value to the next
QUIET_DAYS = 6        # longer than any run of market holidays
SPLIT_FALL = 40       # no ETF falls this much in a day; a unit split looks like this
SPLIT_NOTE = " A drop this big is usually a unit split, not a loss: check your broker's app before reacting."
BODY_LIMIT = 300


@dataclass(frozen=True)
class Alert:
    key: str                  # the same key is never stored twice, so the same news is never sent twice
    title: str
    body: str
    link: str | None = None


def rupees(amount: Decimal, places: int = 0) -> str:
    """Indian digit grouping, without a sign: ₹1,23,456."""
    whole, _, fraction = f"{abs(amount):.{places}f}".partition(".")
    if len(whole) > 3:
        whole = re.sub(r"(?<=\d)(?=(\d\d)+$)", ",", whole[:-3]) + "," + whole[-3:]
    return f"₹{whole}" + (f".{fraction}" if fraction else "")


def day(d: date) -> str:
    return f"{d.day} {d:%b}"


def percent_below(value: Decimal, buy_price: Decimal) -> Decimal:
    """34.2 when the value is 34.2% under the buy price; negative when it is above."""
    return (buy_price - value) / buy_price * 100


def step_of(fall: Decimal) -> int:
    """The deepest whole step reached: 34.2 -> 30, 9.9 -> 0, any gain -> 0."""
    return int(fall // STEP) * STEP if fall >= STEP else 0


def _last_fall(values: list[UnitValue]) -> Decimal:
    """Percent lost between the last two values (0 when there is only one, negative after a rise)."""
    return percent_below(values[-1].value, values[-2].value) if len(values) > 1 else Decimal(0)


def below_buy_price(h: Holding, values: list[UnitValue], step: int) -> tuple[Alert | None, int]:
    """An alert when a deeper step is reached than `step`, the one already told; and the step to remember."""
    last = values[-1]
    fall = percent_below(last.value, h.buy_price)
    now = step_of(fall)
    if now <= step:
        return None, now if fall < step - REARM else step
    loss = (h.buy_price - last.value) * h.quantity
    body = (f"Worth {rupees(last.value, 2)} a unit on {day(last.day)}; you paid {rupees(h.buy_price, 2)}. "
            f"That is {rupees(loss)} down on {h.quantity.normalize():f} units.")
    if _last_fall(values) >= SPLIT_FALL:
        body += SPLIT_NOTE
    title = f"{h.label} is {fall:.1f}% below your buy price"
    return Alert(f"below:{h.key}:{h.buy_price}:{now}:{last.day}", title, body), now


def one_day_fall(h: Holding, values: list[UnitValue], today: date) -> Alert | None:
    fall = _last_fall(values)
    if fall < DAY_FALL or today - values[-1].day > timedelta(days=QUIET_DAYS):
        return None
    before, last = values[-2:]
    body = f"{rupees(before.value, 2)} a unit on {day(before.day)}, {rupees(last.value, 2)} on {day(last.day)}."
    if fall >= SPLIT_FALL:
        body += SPLIT_NOTE
    return Alert(f"fall:{h.key}:{last.day}", f"{h.label} fell {fall:.1f}% since {day(before.day)}", body)


def gone_quiet(h: Holding, values: list[UnitValue], today: date) -> Alert | None:
    """Fall alerts need fresh values. Without them, silence would look like good news."""
    if not values:
        return Alert(f"quiet:{h.key}:never", f"No value found for {h.label}",
                     f"Nothing is stored under the name \"{h.nse_name}\", so its falls are not being watched. "
                     "Run: python3 -m catalystiq.alerts check")
    if today - values[-1].day <= timedelta(days=QUIET_DAYS):
        return None
    return Alert(f"quiet:{h.key}:{values[-1].day}", f"No new value for {h.label} since {day(values[-1].day)}",
                 "Its falls are not being watched. If this Mac was off, that sorts itself out; if not, "
                 "run: python3 -m catalystiq.scheduler status")


def new_filing(h: Holding, f: Filing) -> Alert:
    text = f.text if len(f.text) <= BODY_LIMIT else f.text[:BODY_LIMIT].rsplit(" ", 1)[0] + " …"
    return Alert(f"filing:{f.id}", f"{h.label} filed with NSE: {f.subject}", text or "NSE gives no further text.",
                 f.link)
