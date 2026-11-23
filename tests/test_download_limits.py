"""Download safety: independent compressed / decompressed limits."""
import gzip
import zlib

import pytest

from catalystiq.collectors.nse_announcements import FeedFetcher
from catalystiq.collectors.nse_announcements.http_client import FeedFetchError, ResponseTooLarge
from tests.test_fetch_collect import FakeSession, Resp

BODY = b"<rss><channel></channel></rss>" * 100        # 3,000 bytes


def make(script, **limits):
    s = FakeSession(script)
    return FeedFetcher(s, max_retries=2, backoff_base=0, sleep=lambda _: None, **limits), s


def test_gzip_is_decoded_and_sizes_reported():
    wire = gzip.compress(BODY)
    f, _ = make([Resp(200, wire, {"Content-Encoding": "gzip"})])
    r = f.get("u")
    assert r.content == BODY and r.compressed_bytes == len(wire) and r.content_encoding == "gzip"


def test_deflate_is_decoded():
    f, _ = make([Resp(200, zlib.compress(BODY), {"Content-Encoding": "deflate"})])
    assert f.get("u").content == BODY


def test_decompression_bomb_stopped_by_decompressed_limit():
    bomb = gzip.compress(b"\0" * 50_000_000)          # ~49 KB on the wire, 50 MB decoded
    assert len(bomb) < 100_000
    f, s = make([Resp(200, bomb, {"Content-Encoding": "gzip"})],
                max_compressed=1_000_000, max_decompressed=1_000_000)
    with pytest.raises(ResponseTooLarge, match="decompressed"):
        f.get("u")
    assert s.calls == 1                                # size errors are not retried


def test_compressed_limit_enforced_while_streaming_even_without_content_length():
    wire = gzip.compress(bytes(range(256)) * 4000)     # poorly compressible-ish, no header
    f, s = make([Resp(200, wire, {"Content-Encoding": "gzip"})],
                max_compressed=1000, max_decompressed=10_000_000)
    with pytest.raises(ResponseTooLarge, match="compressed body"):
        f.get("u")
    assert s.calls == 1


def test_lying_small_content_length_is_not_trusted():
    f, _ = make([Resp(200, b"x" * 5000, {"Content-Length": "10"})],
                max_compressed=1000, max_decompressed=10_000)
    with pytest.raises(ResponseTooLarge, match="compressed body"):
        f.get("u")


def test_oversized_content_length_rejected_early():
    f, _ = make([Resp(200, b"tiny", {"Content-Length": "999999999"})], max_compressed=1000)
    with pytest.raises(ResponseTooLarge, match="declared Content-Length"):
        f.get("u")


def test_identity_body_limit():
    f, _ = make([Resp(200, b"x" * 5000)], max_compressed=10_000, max_decompressed=4000)
    with pytest.raises(ResponseTooLarge, match="decompressed"):
        f.get("u")


def test_body_exactly_at_limits_is_accepted():
    f, _ = make([Resp(200, b"x" * 4000)], max_compressed=4000, max_decompressed=4000)
    assert len(f.get("u").content) == 4000


def test_truncated_gzip_is_retried_then_succeeds():
    wire = gzip.compress(BODY)
    f, s = make([Resp(200, wire[: len(wire) // 2], {"Content-Encoding": "gzip"}),
                 Resp(200, wire, {"Content-Encoding": "gzip"})])
    assert f.get("u").content == BODY and s.calls == 2


def test_connection_reset_mid_body_is_retried():
    f, s = make([Resp(200, BODY, fail_after=1024), Resp(200, BODY)])
    assert f.get("u").content == BODY and s.calls == 2


def test_corrupt_gzip_fails_without_retry():
    f, s = make([Resp(200, b"\x1f\x8b" + b"garbage" * 50, {"Content-Encoding": "gzip"})])
    with pytest.raises(FeedFetchError, match="corrupt gzip"):
        f.get("u")
    assert s.calls == 1


def test_unsupported_encoding_rejected():
    f, _ = make([Resp(200, b"x", {"Content-Encoding": "br"})])
    with pytest.raises(FeedFetchError, match="unsupported Content-Encoding"):
        f.get("u")


def test_responses_are_closed():
    r = Resp(200, BODY)
    f, _ = make([r])
    f.get("u")
    assert r.closed
