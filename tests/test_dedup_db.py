from datetime import datetime, timezone

from catalystiq.collectors.nse_announcements.parser import parse_feed
from tests.conftest import SAMPLE_RSS


def items():
    return parse_feed(SAMPLE_RSS, "Online_announcements").items


def test_insert_then_duplicate_ignored(repo):
    a = items()[0]
    assert repo.insert_if_new(a) is True
    assert repo.insert_if_new(a) is False
    assert repo.count() == 1


def test_same_filing_from_other_feed_is_duplicate(repo):
    a = parse_feed(SAMPLE_RSS, "Online_announcements").items[0]
    b = parse_feed(SAMPLE_RSS, "Financial_Results").items[0]
    assert a.dedup_key == b.dedup_key
    repo.insert_if_new(a)
    assert repo.insert_if_new(b) is False


def test_whitespace_and_case_do_not_defeat_dedup():
    a = items()[0]
    from dataclasses import replace
    b = replace(a, company_name="  divgi   TORQTRANSFER systems limited ")
    assert a.dedup_key == b.dedup_key


def test_different_timestamp_is_distinct():
    from dataclasses import replace
    a = items()[0]
    assert a.dedup_key != replace(a, published_at_raw="23-Nov-2026 10:47:03").dedup_key


def test_original_timestamp_and_nulls_stored(repo):
    for a in items():
        repo.insert_if_new(a, datetime(2026, 11, 23, tzinfo=timezone.utc))
    rows = {r["company_name"]: r for r in repo.conn.execute("SELECT * FROM announcements")}
    d = rows["Divgi Torqtransfer Systems Limited"]
    assert d["published_at"] == "2026-11-23T10:47:02+05:30"
    assert d["symbol"] is None
    sg = rows["SG Mart Limited"]
    assert sg["published_at"] is None and sg["published_at_raw"] == "not a date"
    assert rows["UTI Annual Interval Fund - I"]["link"] is None
