"""Reading data/holdings.csv: forgiving about how it was typed, strict about what it means."""
from __future__ import annotations

import subprocess
from decimal import Decimal
from pathlib import Path

import pytest

from catalystiq.alerts import holdings as H

ROOT = Path(__file__).resolve().parents[2]
HEAD = "label,nse_name,kind,quantity,buy_price\n"


def write(tmp_path, text, encoding="utf-8"):
    path = tmp_path / "holdings.csv"
    path.write_bytes(text.encode(encoding))
    return path


def test_reads_a_list_as_people_type_it(tmp_path):
    path = write(tmp_path, "\ufeffLabel, NSE_Name ,kind,quantity,buy_price\r\n"
                           'GOLDBEES,NIPPON  INDIA ETF GOLD BEES,Fund,"1,000","₹1,234.50"\r\n'
                           ",,,,\r\n\r\n"
                           ",Infosys Limited,share,,\r\n")
    gold, infosys = H.load(path)
    assert gold == H.Holding("GOLDBEES", "NIPPON INDIA ETF GOLD BEES", "fund", Decimal(1000), Decimal("1234.50"))
    assert infosys == H.Holding("Infosys Limited", "Infosys Limited", "share")          # no label: the name is used


def test_names_are_compared_without_case_or_extra_spaces():
    assert H.name_key("Bank  Of Baroda ") == H.name_key("Bank of Baroda")


@pytest.mark.parametrize("text, message", [
    ("label,kind\nA,fund\n", "missing: nse_name, quantity, buy_price"),
    (HEAD, "no holdings in it yet"),
    (HEAD + "A,,share,,\n", "line 2: nse_name is empty"),
    (HEAD + "A,X Limited,stock,,\n", "line 2: kind must be fund or share, not 'stock'"),
    (HEAD + "A,X Limited,share,,\nB,Y ETF,fund,10,\n", "line 3: a fund needs both quantity and buy_price"),
    (HEAD + "A,Y ETF,fund,ten,5\n", "line 2: quantity is not a number: 'ten'"),
    (HEAD + "A,Y ETF,fund,10,-5\n", "line 2: buy_price must be more than 0"),
    (HEAD + "A,Y ETF,fund,NaN,5\n", "line 2: quantity must be more than 0"),
    (HEAD + "A,X Limited,share,,\nB,x  limited,share,,\n", "'x limited' is listed twice"),
    (HEAD + "A,X Limited,share,,\na,Y Limited,share,,\n", "label 'a' is listed twice"),
])
def test_a_mistake_is_named_with_its_line(tmp_path, text, message):
    with pytest.raises(H.HoldingsError) as error:
        H.load(write(tmp_path, text))
    assert message in str(error.value)


def test_a_missing_list_says_how_to_make_one(tmp_path):
    with pytest.raises(H.HoldingsError, match="no holdings list yet") as error:
        H.load(tmp_path / "holdings.csv")
    example = str(error.value).split("\n\n", 1)[1]
    assert len(H.load(write(tmp_path, example))) == 2                                  # the example itself is valid


def test_a_list_in_another_encoding_is_refused_not_misread(tmp_path):
    with pytest.raises(H.HoldingsError, match="save it as CSV UTF-8"):
        H.load(write(tmp_path, HEAD + "Café,X Limited,share,,\n", "latin-1"))


@pytest.mark.skipif(not (ROOT / ".git").exists(), reason="not a git checkout")
@pytest.mark.parametrize("path", ["data/holdings.csv", "data/alerts.db", "data/alerts.db.lock", ".env"])
def test_your_list_and_alerts_stay_out_of_git(path):
    assert subprocess.run(["git", "-C", str(ROOT), "check-ignore", "-q", path]).returncode == 0
