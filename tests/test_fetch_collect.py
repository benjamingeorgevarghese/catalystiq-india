from datetime import datetime, timedelta, timezone

import requests

from catalystiq.collectors.nse_announcements import AnnouncementCollector, FeedFetcher
from catalystiq.collectors.nse_announcements.feeds import extract_feed_urls, feed_name
from catalystiq.collectors.nse_announcements.http_client import FeedFetchError
from tests.conftest import SAMPLE_RSS

import pytest


class _Raw:
    """Mimics urllib3's raw response: yields wire bytes in chunks."""
    def __init__(self, data, chunk=1024, fail_after=None):
        self.data, self.chunk, self.fail_after = data, chunk, fail_after

    def stream(self, amt, decode_content=False):
        assert decode_content is False      # we must read undecoded wire bytes
        for i in range(0, len(self.data), self.chunk):
            if self.fail_after is not None and i >= self.fail_after:
                raise requests.ConnectionError("connection reset mid-body")
            yield self.data[i:i + self.chunk]


class Resp:
    """Scripted HTTP response. `content` is the wire body (possibly compressed)."""
    def __init__(self, status, content=b"", headers=None, fail_after=None):
        self.status_code = status
        self.headers = dict(headers or {})
        self.raw = _Raw(content, fail_after=fail_after)
        self.closed = False

    def close(self):
        self.closed = True


class FakeSession:
    """Plays back scripted responses/exceptions, one per .get()."""
    def __init__(self, script):
        self.script, self.calls, self.headers = list(script), 0, {}

    def get(self, url, timeout=None, stream=False, headers=None):
        self.calls += 1
        step = self.script.pop(0)
        if isinstance(step, Exception):
            raise step
        return step


def fetcher(script, retries=3):
    s = FakeSession(script)
    sleeps = []
    return FeedFetcher(s, max_retries=retries, backoff_base=1, sleep=sleeps.append), s, sleeps


def test_retries_transient_then_succeeds():
    f, s, sleeps = fetcher([requests.ConnectionError("x"), Resp(503), Resp(200, b"ok")])
    assert f.get("u").content == b"ok"
    assert s.calls == 3 and sleeps == [1, 2]       # exponential backoff


def test_gives_up_after_retries():
    f, s, _ = fetcher([requests.Timeout("t")] * 4, retries=3)
    with pytest.raises(FeedFetchError, match="4 attempts"):
        f.get("u")
    assert s.calls == 4


def test_non_transient_status_fails_immediately():
    f, s, _ = fetcher([Resp(404)])
    with pytest.raises(FeedFetchError) as e:
        f.get("u")
    assert e.value.http_status == 404 and s.calls == 1


NOW = datetime(2026, 11, 23, 5, 20, tzinfo=timezone.utc)   # = 10:50 IST


def collector(repo, script):
    f, _, _ = fetcher(script)
    return AnnouncementCollector(f, repo, now=lambda: NOW)


def test_collect_ok_then_second_run_all_duplicates(repo):
    c = collector(repo, [Resp(200, SAMPLE_RSS.encode()), Resp(200, SAMPLE_RSS.encode())])
    r1 = c.collect_feed("Online_announcements")
    assert (r1.status, r1.items_seen, r1.items_new, r1.items_rejected) == ("ok", 3, 3, 1)
    r2 = c.collect_feed("Online_announcements")
    assert r2.items_new == 0 and repo.count() == 3


def test_network_failure_is_logged_not_raised(repo):
    c = collector(repo, [Resp(500)] * 4)
    r = c.collect_feed("Online_announcements")
    assert r.status == "error" and repo.count() == 0
    row = repo.conn.execute("SELECT status, error FROM fetch_log").fetchone()
    assert row["status"] == "error" and "500" in row["error"]


def test_bad_xml_is_error_and_other_feeds_continue(repo):
    c = collector(repo, [Resp(200, b"<html/>"), Resp(200, SAMPLE_RSS.encode())])
    results = c.collect(["Broken", "Online_announcements"])
    assert [r.status for r in results] == ["error", "ok"]


def test_stale_feed_is_flagged_but_data_kept(repo):
    f, _, _ = fetcher([Resp(200, SAMPLE_RSS.encode())])
    later = NOW + timedelta(hours=3)                 # feed built 10:49 IST; now 13:50
    r = AnnouncementCollector(f, repo, now=lambda: later).collect_feed("Online_announcements")
    assert r.status == "stale" and r.items_new == 3


def test_discovery_keeps_only_official_hosts():
    html = ('<a href="https://nsearchives.nseindia.com/content/RSS/Board_Meetings.xml">x</a>'
            '<a href="https://evil.example.com/content/RSS/Fake.xml">y</a>')
    found = extract_feed_urls(html)
    assert list(found) == ["Board_Meetings"]
    assert feed_name(found["Board_Meetings"]) == "Board_Meetings"


def test_identifies_itself_with_our_user_agent():
    from catalystiq import config
    real = FeedFetcher(requests.Session())
    assert real.session.headers["User-Agent"] == config.USER_AGENT
