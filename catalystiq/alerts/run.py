"""One check of your holdings: find what is new, remember it, and send what has not been sent."""
from __future__ import annotations

import sqlite3
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from pathlib import Path
from typing import Callable, Iterable

from catalystiq.viewer import queries as Q

from . import holdings as H
from . import rules as R
from . import sources as S
from . import store as ST
from .deliver import Channel, DeliveryError

FILING_DAYS = 7       # the first run looks back this far; after that, each filing is told once
RESEND_DAYS = 3       # a channel set up later gets only recent alerts, not the whole history


@dataclass
class Outcome:
    found: int = 0
    sent: dict[str, int] = field(default_factory=dict)
    problems: list[str] = field(default_factory=list)          # alerts that could not be delivered


def find(main: sqlite3.Connection, holdings: Iterable[H.Holding], told: Callable[[H.Holding], int],
         now: datetime) -> tuple[list[R.Alert], dict]:
    """Everything worth telling you now, and the fall steps to remember. `told` gives the step already told."""
    names, today = S.names_in_use(main), now.astimezone(Q.IST).date()
    falls: list[R.Alert | None] = []
    filings: list[R.Alert] = []
    steps = {}
    for h in holdings:
        own = names.get(h.key, [])
        if h.kind == "fund":
            values = S.fund_values(main, own)
            falls.append(R.gone_quiet(h, values, today))
            if values:
                alert, step = R.below_buy_price(h, values, told(h))
                steps[h.key] = (h.buy_price, step)
                falls += [alert, R.one_day_fall(h, values, today)]
        filings += [R.new_filing(h, f) for f in S.filings_since(main, own, now - timedelta(days=FILING_DAYS))]
    return [a for a in falls if a] + filings, steps


def preview(main_db: str | Path, alerts_db: str | Path, holdings_file: str | Path, now: datetime) -> list[R.Alert]:
    """What the next run would add. Sends nothing and writes nothing."""
    holdings = H.load(holdings_file)
    main = Q.open_readonly(main_db)
    store = ST.connect(alerts_db) if Path(alerts_db).exists() else None
    try:
        alerts, _ = find(main, holdings, lambda h: ST.step(store, h.key, h.buy_price) if store else 0, now)
        known = ST.known(store, [a.key for a in alerts]) if store else set()
        return [a for a in alerts if a.key not in known]
    finally:
        main.close()
        if store:
            store.close()


def send_waiting(store: sqlite3.Connection, channels: Iterable[Channel], now: datetime, outcome: Outcome) -> None:
    """Each channel gets what it has not delivered yet. One failing does not hold up the others."""
    for channel in channels:
        waiting = ST.unsent(store, channel.name, now - timedelta(days=RESEND_DAYS))
        if not waiting:
            continue
        try:
            channel.send([alert for _, alert in waiting])
        except DeliveryError as exc:
            outcome.problems.append(str(exc))
            continue
        ST.mark_sent(store, [i for i, _ in waiting], channel.name, now)
        outcome.sent[channel.name] = len(waiting)


def run(main_db: str | Path, alerts_db: str | Path, holdings_file: str | Path, channels: Iterable[Channel],
        now: datetime) -> Outcome:
    """Check once. If your list or the database cannot be read, say so once a day: silence would look like good
    news."""
    outcome = Outcome()
    store = ST.connect(alerts_db)
    try:
        problem = None
        try:
            holdings = H.load(holdings_file)
            main = Q.open_readonly(main_db)
        except (H.HoldingsError, Q.ViewerError) as exc:
            problem = exc
            alerts, steps = [R.Alert(f"off:{now.astimezone(Q.IST).date()}", "Alerts for your holdings are off",
                                     str(exc).splitlines()[0])], {}
        else:
            try:
                alerts, steps = find(main, holdings, lambda h: ST.step(store, h.key, h.buy_price), now)
            finally:
                main.close()
        outcome.found = ST.save(store, alerts, steps, now)
        send_waiting(store, channels, now, outcome)
        if problem:
            raise problem
        return outcome
    finally:
        store.close()
