"""HTTP fetching with timeouts, bounded retries and size limits.

Retries only transient problems (connection errors, timeouts, truncated
bodies, HTTP 429 and 5xx) with exponential backoff. Anything else (e.g.
403/404, oversized or undecodable responses) fails at once.

Size safety: we ask the server for gzip/deflate, read the *raw* wire bytes
ourselves and decompress them incrementally. That lets two independent
limits apply while reading:
  * max_compressed   - wire bytes received (Content-Length is only used for
                       an early rejection, never trusted as the sole check)
  * max_decompressed - bytes after decoding (stops decompression bombs; the
                       decoder is never asked for more than the remaining
                       allowance)
"""
from __future__ import annotations

import time
import zlib
from dataclasses import dataclass
from typing import Callable

import requests

from catalystiq import config

_CHUNK = 64 * 1024


class FeedFetchError(Exception):
    """Fetching failed after all retries (or with a non-retryable problem)."""

    def __init__(self, message: str, http_status: int | None = None):
        super().__init__(message)
        self.http_status = http_status


class ResponseTooLarge(FeedFetchError):
    """A compressed or decompressed size limit was exceeded (not retried)."""


class _Transient(Exception):
    """Internal: a retryable failure while reading the body."""


@dataclass
class FetchResult:
    content: bytes            # decoded body
    http_status: int
    compressed_bytes: int     # bytes received on the wire
    content_encoding: str     # 'identity', 'gzip' or 'deflate'


def _decoder(encoding: str):
    """Return a zlib decompressor for the declared Content-Encoding."""
    if encoding == "gzip":
        return zlib.decompressobj(16 + zlib.MAX_WBITS)
    if encoding == "deflate":
        return zlib.decompressobj()   # zlib-wrapped deflate (RFC 9110)
    return None                       # identity


class FeedFetcher:
    def __init__(self, session: requests.Session | None = None,
                 max_retries: int = config.MAX_RETRIES,
                 backoff_base: float = config.BACKOFF_BASE_S,
                 timeout: float = config.REQUEST_TIMEOUT_S,
                 max_compressed: int = config.MAX_COMPRESSED_BYTES,
                 max_decompressed: int = config.MAX_DECOMPRESSED_BYTES,
                 sleep: Callable[[float], None] = time.sleep):
        self.session = session or requests.Session()
        # Must overwrite: Session ships a default "python-requests" User-Agent,
        # which setdefault would keep (and NSE stalls that agent).
        self.session.headers["User-Agent"] = config.USER_AGENT
        self.max_retries, self.backoff_base = max_retries, backoff_base
        self.timeout, self._sleep = timeout, sleep
        self.max_compressed, self.max_decompressed = max_compressed, max_decompressed

    def get(self, url: str) -> FetchResult:
        """GET `url`; return the decoded body or raise FeedFetchError."""
        last_error = "unknown error"
        last_status: int | None = None
        for attempt in range(self.max_retries + 1):
            try:
                resp = self.session.get(
                    url, timeout=self.timeout, stream=True,
                    headers={"Accept-Encoding": "gzip, deflate"})
            except (requests.ConnectionError, requests.Timeout) as exc:
                last_error, last_status = f"{type(exc).__name__}: {exc}", None
            else:
                try:
                    if resp.status_code == 200:
                        try:
                            return self._read_body(resp)
                        except _Transient as exc:
                            last_error, last_status = str(exc), 200
                    else:
                        last_status = resp.status_code
                        last_error = f"HTTP {resp.status_code}"
                        if resp.status_code != 429 and resp.status_code < 500:
                            raise FeedFetchError(last_error, last_status)  # not transient
                finally:
                    resp.close()
            if attempt < self.max_retries:
                self._sleep(self.backoff_base * (2 ** attempt))
        raise FeedFetchError(f"{last_error} after {self.max_retries + 1} attempts", last_status)

    def _read_body(self, resp) -> FetchResult:
        encoding = (resp.headers.get("Content-Encoding") or "identity").strip().lower()
        if encoding not in ("identity", "gzip", "deflate"):
            raise FeedFetchError(f"unsupported Content-Encoding: {encoding!r}", 200)

        declared = resp.headers.get("Content-Length")
        if declared and declared.isdigit() and int(declared) > self.max_compressed:
            raise ResponseTooLarge(
                f"declared Content-Length {declared} exceeds compressed limit "
                f"{self.max_compressed}", 200)

        decoder = _decoder(encoding)
        received, out = 0, bytearray()

        def emit(data: bytes) -> None:
            out.extend(data)
            if len(out) > self.max_decompressed:
                raise ResponseTooLarge(
                    f"decompressed body exceeds limit {self.max_decompressed} bytes", 200)

        try:
            # decode_content=False: we get the bytes exactly as sent on the wire.
            for chunk in resp.raw.stream(_CHUNK, decode_content=False):
                received += len(chunk)
                if received > self.max_compressed:
                    raise ResponseTooLarge(
                        f"compressed body exceeds limit {self.max_compressed} bytes", 200)
                if decoder is None:
                    emit(chunk)
                    continue
                data = chunk
                while data:
                    # Never let the decoder produce more than one byte past the allowance.
                    allowance = self.max_decompressed - len(out) + 1
                    emit(decoder.decompress(data, allowance))
                    data = decoder.unconsumed_tail
        except zlib.error as exc:
            raise FeedFetchError(f"corrupt {encoding} body: {exc}", 200) from exc
        except (requests.RequestException, OSError) as exc:
            raise _Transient(f"body read failed: {type(exc).__name__}: {exc}") from exc
        except Exception as exc:  # urllib3 ProtocolError etc. (truncated body)
            if isinstance(exc, FeedFetchError):
                raise
            raise _Transient(f"body read failed: {type(exc).__name__}: {exc}") from exc

        if decoder is not None:
            emit(decoder.flush())
            if not decoder.eof:
                raise _Transient(f"truncated {encoding} body")
        return FetchResult(bytes(out), 200, received, encoding)
