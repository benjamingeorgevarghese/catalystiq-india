"""Your holdings: data/holdings.csv, written by you and never in git.

    label,nse_name,kind,quantity,buy_price
    GOLDBEES,NIPPON INDIA ETF GOLD BEES,fund,10,90.00
    Infosys,Infosys Limited,share,,

label      the short name used in alerts
nse_name   the name NSE prints on its filings (`check` suggests names when one is not found)
kind       fund (an ETF) or share
quantity, buy_price   needed for a fund, because its alerts compare the two; optional for a share
"""
from __future__ import annotations

import csv
from dataclasses import dataclass
from decimal import Decimal, InvalidOperation
from pathlib import Path

DEFAULT_PATH = Path(__file__).resolve().parents[2] / "data" / "holdings.csv"
COLUMNS = ("label", "nse_name", "kind", "quantity", "buy_price")
KINDS = ("fund", "share")
EXAMPLE = ("label,nse_name,kind,quantity,buy_price\n"
           "GOLDBEES,NIPPON INDIA ETF GOLD BEES,fund,10,90.00\n"
           "Infosys,Infosys Limited,share,,")


class HoldingsError(Exception):
    """The holdings list is missing or has a mistake; the message says where."""


@dataclass(frozen=True)
class Holding:
    label: str
    nse_name: str
    kind: str
    quantity: Decimal | None = None
    buy_price: Decimal | None = None

    @property
    def key(self) -> str:
        return name_key(self.nse_name)


def name_key(name: str | None) -> str:
    """For comparing names: NSE writes both 'Bank Of Baroda' and 'Bank of Baroda', sometimes with extra spaces."""
    return " ".join((name or "").split()).casefold()


def _number(text: str, column: str, where: str) -> Decimal | None:
    cleaned = text.replace(",", "").replace("₹", "").strip()
    if not cleaned:
        return None
    try:
        value = Decimal(cleaned)
    except InvalidOperation:
        raise HoldingsError(f"{where}: {column} is not a number: {text!r}") from None
    if not value.is_finite() or value <= 0:
        raise HoldingsError(f"{where}: {column} must be more than 0")
    return value


def _holding(row: dict, where: str) -> Holding:
    text = {c: " ".join((row.get(c) or "").split()) for c in COLUMNS}
    if not text["nse_name"]:
        raise HoldingsError(f"{where}: nse_name is empty")
    label = text["label"] or text["nse_name"]
    kind = text["kind"].lower()
    if kind not in KINDS:
        raise HoldingsError(f"{where}: kind must be fund or share, not {text['kind']!r}")
    quantity = _number(text["quantity"], "quantity", where)
    buy_price = _number(text["buy_price"], "buy_price", where)
    if kind == "fund" and (quantity is None or buy_price is None):
        raise HoldingsError(f"{where}: a fund needs both quantity and buy_price")
    return Holding(label, text["nse_name"], kind, quantity, buy_price)


def load(path: str | Path | None = None) -> list[Holding]:
    """Read the list. Raises HoldingsError with the line number when something is wrong."""
    p = Path(path) if path else DEFAULT_PATH
    if not p.exists():
        raise HoldingsError(f"no holdings list yet. Create {p} like this:\n\n{EXAMPLE}")
    try:
        with p.open(encoding="utf-8-sig", newline="") as f:      # -sig: Excel can add an invisible mark at the start
            reader = csv.DictReader(f, skipinitialspace=True)
            reader.fieldnames = [(name or "").strip().lower() for name in reader.fieldnames or []]
            missing = [c for c in COLUMNS if c not in reader.fieldnames]
            if missing:
                raise HoldingsError(f"{p.name}: the first line must name the columns; missing: {', '.join(missing)}")
            found = [_holding(row, f"{p.name} line {reader.line_num}") for row in reader
                     if any(isinstance(v, str) and v.strip() for v in row.values())]
    except UnicodeDecodeError:
        raise HoldingsError(f"{p.name} could not be read: save it as CSV UTF-8") from None
    if not found:
        raise HoldingsError(f"{p.name} has no holdings in it yet. For example:\n\n{EXAMPLE}")
    for what, values in (("label", [h.label.casefold() for h in found]), ("nse_name", [h.key for h in found])):
        twice = sorted({v for v in values if values.count(v) > 1})
        if twice:
            raise HoldingsError(f"{p.name}: {what} {twice[0]!r} is listed twice; put it on one line, "
                                "with the total quantity and your average price")
    return found
