"""Every timestamp shape from the 23-feed audit, plus lossless extraction."""
from datetime import date, timedelta

import pytest

from catalystiq.collectors.nse_announcements.parser import (
    extract_attributes, extract_category, parse_feed, parse_timestamp, split_title)

IST = timedelta(hours=5, minutes=30)


@pytest.mark.parametrize("raw, iso_parts, precision, fmt", [
    ("23-Nov-2026 10:47:09", (2026, 11, 23, 10, 47, 9), "second", "dmy_hms"),
    ("11-SEP-2026 17:49:09", (2026, 9, 11, 17, 49, 9), "second", "dmy_hms"),       # upper-case month
    ("24-MAY-2025 22:28.31", (2025, 5, 24, 22, 28, 31), "second", "dmy_hm_dot_s"),
    ("20-Nov-2026 18:34",    (2026, 11, 20, 18, 34, 0), "minute", "dmy_hm"),
    ("2026-11-20 18:59:25",  (2026, 11, 20, 18, 59, 25), "second", "ymd_hms"),
    ("Sat, 21 Nov 2026 00:00:00 +0530", (2026, 11, 21, 0, 0, 0), "second", "rfc822"),
])
def test_known_formats(raw, iso_parts, precision, fmt):
    ts = parse_timestamp(raw)
    v = ts.value
    assert (v.year, v.month, v.day, v.hour, v.minute, v.second) == iso_parts
    assert v.utcoffset() == IST
    assert (ts.precision, ts.format) == (precision, fmt)


def test_date_only_has_no_invented_time():
    ts = parse_timestamp("21-Nov-2026")
    assert ts.value == date(2026, 11, 21) and ts.precision == "date"


@pytest.mark.parametrize("raw", [None, "", " ", "garbage", "2026-13-45", "31-Feb-2026 10:00:00",
                                 "AS ON DATE : 22-NOV-26", "23/11/2026 10:47"])
def test_unknown_or_invalid_is_none(raw):
    assert parse_timestamp(raw) is None


def feed(pubdates):
    items = "".join(f"<item><title>C{i}</title><description>d{i}</description>"
                    f"<pubDate>{p}</pubDate></item>" for i, p in enumerate(pubdates))
    return f"<rss><channel>{items}</channel></rss>"


def test_serialised_precision_matches_source():
    pf = parse_feed(feed(["23-Nov-2026 10:47:09", "20-Nov-2026 18:34", "21-Nov-2026", ""]), "x")
    assert [a.published_at_iso for a in pf.items] == [
        "2026-11-23T10:47:09+05:30",
        "2026-11-20T18:34+05:30",       # no fabricated seconds
        "2026-11-21",                   # no fabricated time
        None,                           # missing stays missing
    ]
    assert [a.published_precision for a in pf.items] == ["second", "minute", "date", None]
    assert pf.items[3].published_at_raw is None


def test_unparseable_keeps_raw_string():
    a = parse_feed(feed(["sometime on Monday"]), "x").items[0]
    assert a.published_at is None and a.published_at_raw == "sometime on Monday"


# --- attributes ------------------------------------------------------------

def test_corporate_action_attributes_ordered_and_verbatim():
    d = ("SERIES:EQ |PURPOSE:FACE VALUE SPLIT (SUB-DIVISION) - FROM RS 10/- PER SHARE TO RS 2/- "
         "PER SHARE |FACE VALUE:10 |RECORD DATE:30-Nov-2026 |BOOK CLOSURE START DATE:-")
    assert extract_attributes(d) == [
        ["SERIES", "EQ"],
        ["PURPOSE", "FACE VALUE SPLIT (SUB-DIVISION) - FROM RS 10/- PER SHARE TO RS 2/- PER SHARE"],
        ["FACE VALUE", "10"],
        ["RECORD DATE", "30-Nov-2026"],
        ["BOOK CLOSURE START DATE", "-"],
    ]


def test_duplicate_keys_preserved_in_order():
    assert extract_attributes("NOTE: a |NOTE: b") == [["NOTE", "a"], ["NOTE", "b"]]


def test_positional_segments_kept_with_null_key():
    d = "VEEGALAND|Veegaland Developers Limited|Original|Regulation 7 (2)|-"
    assert extract_attributes(d) == [[None, "VEEGALAND"], [None, "Veegaland Developers Limited"],
                                     [None, "Original"], [None, "Regulation 7 (2)"], [None, "-"]]


def test_body_sentence_with_colon_is_not_mistaken_for_a_key():
    d = ("Divgi Torqtransfer Systems Limited has informed the Exchange regarding "
         "'Results: Q2' |SUBJECT: Updates")
    attrs = extract_attributes(d)
    assert attrs[0][0] is None and attrs[0][1].startswith("Divgi")
    assert attrs[1] == ["SUBJECT", "Updates"]


def test_attributes_empty_input():
    assert extract_attributes(None) == [] and extract_attributes("  ") == []


def test_category_with_and_without_leading_pipe():
    assert extract_category("text |SUBJECT: Declaration of NAV") == "Declaration of NAV"
    assert extract_category("SUBJECT : Daily Buy-Back of equity shares") == "Daily Buy-Back of equity shares"
    assert extract_category("Board Meeting Intimation |Meeting Date: 26-Nov-2026") is None


# --- titles ----------------------------------------------------------------

def test_split_title_exdate():
    assert split_title("Zee Entertainment Enterprises Limited - Ex-Date: 25-Nov-2026 ") == (
        "Zee Entertainment Enterprises Limited", [["Ex-Date", "25-Nov-2026"]])


@pytest.mark.parametrize("t", ["Bajaj Auto Limited", "UTI Mutual Fund - UTI FTIF - Sr XXXVI - I (1574 D) - DP-GO",
                               "Indian Emulsifiers Limited-RE", None])
def test_split_title_leaves_other_titles_unchanged(t):
    assert split_title(t) == (t, [])


def test_stored_company_name_is_still_the_raw_title_in_step1():
    # Dedup keys must not change until Step 2 adds a separate column.
    doc = ("<rss><channel><item><title>Zee Ltd - Ex-Date: 25-Nov-2026</title>"
           "<description>d</description></item></channel></rss>")
    assert parse_feed(doc, "x").items[0].company_name == "Zee Ltd - Ex-Date: 25-Nov-2026"
