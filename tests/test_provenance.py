"""announcement_sources and fetch_log linkage, through the repository and the collector."""
from datetime import datetime, timedelta, timezone

import pytest
import requests

from catalystiq.collectors.nse_announcements import AnnouncementCollector, FeedFetcher
from catalystiq.collectors.nse_announcements.parser import parse_feed
from tests.conftest import SAMPLE_RSS
from tests.test_fetch_collect import FakeSession, Resp

T0 = datetime(2026, 11, 23, 5, 20, tzinfo=timezone.utc)


def first_item(feed):
    return parse_feed(SAMPLE_RSS, feed).items[0]


def sources(repo):
    return [dict(r) for r in repo.conn.execute("SELECT * FROM announcement_sources ORDER BY feed_name")]


def test_new_announcement_creates_source_row(repo):
    fid = repo.begin_fetch("Online_announcements", "u", T0)
    s = repo.record_sighting(first_item("Online_announcements"), fetch_id=fid, seen_at=T0)
    assert s.is_new
    [row] = sources(repo)
    assert row["feed_name"] == "Online_announcements" and row["first_seen_at"] == row["last_seen_at"]
    assert row["first_seen_fetch_id"] == row["last_seen_fetch_id"] == fid


def test_duplicate_from_same_feed_updates_last_seen_only(repo):
    a = first_item("Online_announcements")
    f1 = repo.begin_fetch("Online_announcements", "u", T0)
    repo.record_sighting(a, fetch_id=f1, seen_at=T0)
    later = T0 + timedelta(minutes=5)
    f2 = repo.begin_fetch("Online_announcements", "u", later)
    s = repo.record_sighting(a, fetch_id=f2, seen_at=later)
    assert not s.is_new and repo.count() == 1
    [row] = sources(repo)
    assert row["first_seen_at"] < row["last_seen_at"] and row["first_seen_fetch_id"] == f1 and row["last_seen_fetch_id"] == f2
    ann = repo.conn.execute("SELECT first_seen_at, last_seen_at, first_seen_fetch_id FROM announcements").fetchone()
    assert ann["first_seen_at"] == row["first_seen_at"] and ann["last_seen_at"] == row["last_seen_at"]
    assert ann["first_seen_fetch_id"] == f1                                       # immutable evidence link


def test_same_announcement_from_second_feed_adds_provenance_but_not_a_row(repo):
    repo.record_sighting(first_item("Online_announcements"), fetch_id=None, seen_at=T0)
    s = repo.record_sighting(first_item("Integrated_Filing_Financials"), fetch_id=None, seen_at=T0 + timedelta(seconds=30))
    assert not s.is_new and repo.count() == 1
    assert [r["feed_name"] for r in sources(repo)] == ["Integrated_Filing_Financials", "Online_announcements"]
    assert repo.conn.execute("SELECT source_feed FROM announcements").fetchone()[0] == "Online_announcements"  # first feed kept


def test_older_sighting_never_moves_last_seen_backwards(repo):
    a = first_item("Online_announcements")
    repo.record_sighting(a, fetch_id=None, seen_at=T0 + timedelta(hours=1))
    repo.record_sighting(a, fetch_id=None, seen_at=T0)
    assert repo.conn.execute("SELECT last_seen_at FROM announcements").fetchone()[0].startswith("2026-11-23T06:20")
    assert sources(repo)[0]["last_seen_at"].startswith("2026-11-23T06:20")


def test_new_announcement_stores_attributes_precision_and_flags(repo):
    for a in parse_feed(SAMPLE_RSS, "Online_announcements").items:
        from catalystiq.collectors.nse_announcements.quality import detect_flags
        repo.record_sighting(a, fetch_id=None, seen_at=T0, flags=detect_flags(a, T0))
    r = repo.conn.execute("SELECT * FROM announcements WHERE title_raw LIKE 'Divgi%'").fetchone()
    assert r["published_precision"] == "second" and r["published_format"] == "dmy_hms" and r["dedup_version"] == 1
    import json
    assert json.loads(r["attributes_json"]) == [[None, "Divgi has informed the Exchange regarding results."],
                                                ["SUBJECT", "Updates"]]
    flags = {x[0] for x in repo.conn.execute("SELECT flag FROM announcement_quality_flags")}
    assert {"ts_unparseable", "link_missing"} <= flags


# ------------------------------------------------------------------ collector end-to-end
def collector(repo, responses):
    f = FeedFetcher(FakeSession(responses), max_retries=0, sleep=lambda _: None)
    clock = iter(float(i) for i in range(1000))
    wall = iter(T0 + timedelta(minutes=5 * i) for i in range(1000))        # each fetch is 5 minutes later
    return AnnouncementCollector(f, repo, now=lambda: next(wall), clock=lambda: next(clock))


def test_two_runs_add_no_duplicates_and_link_every_sighting_to_a_fetch(repo):
    c = collector(repo, [Resp(200, SAMPLE_RSS.encode()), Resp(200, SAMPLE_RSS.encode())])
    r1 = c.collect_feed("Online_announcements")
    assert r1.items_new == 3 and repo.count() == 3
    r2 = c.collect_feed("Online_announcements")
    assert r2.items_new == 0 and repo.count() == 3
    fetches = [dict(r) for r in repo.conn.execute("SELECT * FROM fetch_log ORDER BY id")]
    assert [f["status"] for f in fetches] == ["ok", "ok"]                         # 'running' always resolved
    srcs = sources(repo)
    assert len(srcs) == 3 and all(s["first_seen_fetch_id"] == fetches[0]["id"] and s["last_seen_fetch_id"] == fetches[1]["id"]
                                  for s in srcs)


def test_fetch_log_records_sizes_duration_and_item_time_range(repo):
    import gzip
    wire = gzip.compress(SAMPLE_RSS.encode())
    c = collector(repo, [Resp(200, wire, {"Content-Encoding": "gzip"})])
    c.collect_feed("Online_announcements")
    f = repo.conn.execute("SELECT * FROM fetch_log").fetchone()
    assert f["bytes_compressed"] == len(wire) and f["bytes_decoded"] == len(SAMPLE_RSS.encode())
    assert f["duration_ms"] == 1000 and f["parser_version"] == 2
    assert f["items_without_timestamp"] == 1                                        # the unparseable one
    assert f["oldest_item_at"] == "2026-11-23T10:47:00+05:30" and f["newest_item_at"] == "2026-11-23T10:47:02+05:30"


@pytest.mark.parametrize("script, kind", [
    ([Resp(404)], "http"),
    ([requests.ConnectionError("down")], "network"),
    ([Resp(200, b"x" * 50, {"Content-Length": "999999999"})], "size_limit"),
    ([Resp(200, b'<!DOCTYPE r [<!ENTITY a "b">]><rss><channel/></rss>')], "forbidden_xml"),
    ([Resp(200, b"<rss><channel>")], "parse"),
])
def test_error_kinds_recorded(repo, script, kind):
    c = collector(repo, script)
    r = c.collect_feed("Online_announcements")
    assert r.status == "error" and r.error_kind == kind
    row = repo.conn.execute("SELECT status, error_kind FROM fetch_log").fetchone()
    assert (row["status"], row["error_kind"]) == ("error", kind) and repo.count() == 0


def test_storage_failure_rolls_back_feed_marks_error_and_raises(repo, monkeypatch):
    c = collector(repo, [Resp(200, SAMPLE_RSS.encode())])
    calls = {"n": 0}
    real = repo.record_sighting

    def flaky(*a, **kw):
        calls["n"] += 1
        if calls["n"] == 2:
            raise RuntimeError("disk full")
        return real(*a, **kw)
    monkeypatch.setattr(repo, "record_sighting", flaky)
    with pytest.raises(RuntimeError, match="disk full"):
        c.collect_feed("Online_announcements")
    assert repo.count() == 0                                                         # first item rolled back too
    row = repo.conn.execute("SELECT status, error_kind, items_new FROM fetch_log").fetchone()
    assert (row["status"], row["error_kind"], row["items_new"]) == ("error", "storage", 0)


def test_crash_mid_fetch_leaves_a_visible_running_row(repo):
    class Boom:
        headers = {}
        def get(self, *a, **k):
            raise KeyboardInterrupt
    c = AnnouncementCollector(FeedFetcher(Boom(), max_retries=0), repo, now=lambda: T0)
    with pytest.raises(KeyboardInterrupt):
        c.collect_feed("Online_announcements")
    assert repo.conn.execute("SELECT status FROM fetch_log").fetchone()[0] == "running"
