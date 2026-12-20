from datetime import datetime, timezone

import pytest

from catalystiq.collectors.nse_announcements.parser import parse_feed
from catalystiq.collectors.nse_announcements.quality import detect_flags, filename_time

FIRST_SEEN = datetime(2026, 11, 23, 6, 0, tzinfo=timezone.utc)      # 11:30 IST


def flags_for(pub, link="https://x/y.pdf", title="Acme Limited", desc="d", seen=FIRST_SEEN):
    xml = (f"<rss><channel><item><title>{title}</title><link>{link}</link><description>{desc}</description>"
           f"<pubDate>{pub}</pubDate></item></channel></rss>")
    return {f.flag: f for f in detect_flags(parse_feed(xml, "F").items[0], seen)}


def test_clean_item_has_no_flags():
    assert flags_for("23-Nov-2026 10:00:00") == {}


@pytest.mark.parametrize("link, pub, expected", [
    ("https://x/STMT_21112026020449_WEB.xml", "21-Nov-2026 14:04:23", True),     # filename 02:04:49 vs 14:04:23 (+11:59:34)
    ("https://x/RPT_24052025102831_WEB.xml", "24-MAY-2025 22:28.31", True),
    ("https://x/IT_20261123_104356137.xml", "23-Nov-2026 22:43:56", True),       # yyyymmdd_HHMMSSmmm shape
    ("https://x/A_23112026104555_x.pdf", "23-Nov-2026 10:47:02", False),        # matches within seconds
    ("https://x/A_20112026023223_x.pdf", "23-Nov-2026 06:27:15", False),        # days apart: original-submission file
    ("https://x/AM_23112026100000_x.pdf", "23-Nov-2026 10:00:00", False),       # morning, equal
    ("https://x/nodate.pdf", "21-Nov-2026 14:04:23", False),
])
def test_filename_12h_discrepancy(link, pub, expected):
    assert ("ts_filename_12h_discrepancy" in flags_for(pub, link=link, seen=datetime(2027, 1, 1, tzinfo=timezone.utc))) is expected


def test_discrepancy_flag_is_informational_unverified_and_keeps_pubdate():
    f = flags_for("21-Nov-2026 14:04:23", link="https://x/STMT_21112026020449_WEB.xml",
                  seen=datetime(2027, 1, 1, tzinfo=timezone.utc))["ts_filename_12h_discrepancy"]
    assert f.severity == "info" and "UNVERIFIED" in f.detail["note"]
    assert f.detail["published_at_raw"] == "21-Nov-2026 14:04:23" and f.detail["filename_time"] == "2026-11-21T02:04:49"
    a = parse_feed("<rss><channel><item><title>T</title><link>https://x/STMT_21112026020449_WEB.xml</link>"
                   "<description>d</description><pubDate>21-Nov-2026 14:04:23</pubDate></item></channel></rss>", "F").items[0]
    assert a.published_at_iso == "2026-11-21T14:04:23+05:30"                       # never corrected


def test_midnight_exact_flagged_but_00_01_25_is_not():
    assert "ts_midnight_exact" in flags_for("Sat, 21 Nov 2026 00:00:00 +0530", seen=datetime(2027, 1, 1, tzinfo=timezone.utc))
    assert "ts_midnight_exact" not in flags_for("23-Nov-2026 00:01:25")
    assert "ts_midnight_exact" not in flags_for("21-Nov-2026")                      # date-only precision, not midnight


def test_missing_and_unparseable_timestamps():
    assert "ts_missing" in flags_for("")
    f = flags_for("sometime Monday")
    assert "ts_unparseable" in f and f["ts_unparseable"].detail == {"raw": "sometime Monday"}
    assert "ts_missing" not in f


def test_future_dated():
    assert "ts_future_dated" in flags_for("23-Nov-2026 12:00:00")                   # 06:30 UTC vs first seen 06:00 UTC (+5 min tol.)
    assert "ts_future_dated" not in flags_for("23-Nov-2026 11:34:00")               # 06:04 UTC, inside tolerance
    assert "ts_future_dated" in flags_for("24-Nov-2026")                            # date-only, tomorrow
    assert "ts_future_dated" not in flags_for("23-Nov-2026")


def test_title_link_description_flags():
    f = flags_for("23-Nov-2026 10:00:00", link="", title="Zee Ltd - Ex-Date: 25-Nov-2026", desc="")
    assert {"title_has_suffix", "link_missing", "description_missing"} <= set(f)
    assert f["title_has_suffix"].detail["company_name_clean"] == "Zee Ltd"


def test_filename_time_parser():
    assert filename_time("https://x/a_23112026104641_b.pdf").isoformat() == "2026-11-23T10:46:41"
    assert filename_time("https://x/IT_27602_WebXMLFile_20261123_104356137.xml").isoformat() == "2026-11-23T10:43:56"
    assert filename_time("https://x/a_99999999999999_b.pdf") is None                 # impossible date
    assert filename_time(None) is None
