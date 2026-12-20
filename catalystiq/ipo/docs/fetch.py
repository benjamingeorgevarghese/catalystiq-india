"""Downloading IPO documents, only when the owner asks (decision D1), and reading their pages.

Rules for every download:
  * Only documents in the registry, i.e. links the watcher found in NSE's official feeds
    on nsearchives.nseindia.com. The database refuses a download row for any other URL.
  * Politeness:
      - one file at a time, with a pause between two downloads;
      - the shared fetcher's User-Agent and retries (at most 3);
      - at most config.MAX_DOCUMENTS_PER_BATCH documents per command.
  * Refusals: if NSE refuses a download (HTTP 403 or 429), the rest of the batch is not
    sent, and no new batch starts for an hour. Nothing is sent either while the watcher
    has paused a feed because NSE was refusing it.
  * Limits: 80 MB per file. A zip may hold at most 50 files and 300 MB once unpacked;
    a zip that breaks a limit is refused whole, and nothing from it is stored.
  * A body that is neither a PDF nor a zip (an HTML error page, say) is not stored.
  * A document that already has a stored file is not downloaded again.
Every attempt is logged in ipo_downloads, failures included.
"""
from __future__ import annotations

import io
import time
import zipfile
import zlib
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from typing import Callable

from catalystiq.collectors.nse_announcements.http_client import FeedFetchError, ResponseTooLarge
from catalystiq.ipo import config
from catalystiq.ipo.watcher.cooldown import REFUSAL_HTTP_STATUSES, cooldown, is_refusal
from catalystiq.ipo.watcher.store import IpoRepository, from_utc_iso

from .pdftext import read_pdf
from .store import DocsRepository, FileStore, Member, StorageError, sha256_of, sniff_kind


class ZipRefused(Exception):
    def __init__(self, kind: str, message: str):
        super().__init__(message)
        self.kind = kind                      # zip_limit | content


def unpack_zip(data: bytes) -> list[tuple[Member, bytes | None]]:
    """Every entry of a zip, with the bytes of each PDF in it. Raises ZipRefused if a limit is broken."""
    try:
        zf = zipfile.ZipFile(io.BytesIO(data))
        infos = zf.infolist()
    except (zipfile.BadZipFile, zlib.error, NotImplementedError, RuntimeError, EOFError, ValueError) as exc:
        raise ZipRefused("content", f"not a readable zip: {exc}") from exc
    if len(infos) > config.MAX_ZIP_MEMBERS:
        raise ZipRefused("zip_limit", f"the zip holds {len(infos)} entries; the limit is {config.MAX_ZIP_MEMBERS}")
    if sum(i.file_size for i in infos) > config.MAX_ZIP_TOTAL_BYTES:
        raise ZipRefused("zip_limit", f"the zip unpacks to more than {config.MAX_ZIP_TOTAL_BYTES:,} bytes")
    out: list[tuple[Member, bytes | None]] = []
    total = 0
    for index, info in enumerate(infos):
        name = info.filename.replace("\x00", "")           # kept as data only, never used as a path
        if info.is_dir():
            out.append((Member(index, name, 0, "folder"), None))
            continue
        if info.flag_bits & 0x1:
            out.append((Member(index, name, info.file_size, "encrypted"), None))
            continue
        if info.file_size > config.MAX_DOCUMENT_BYTES:
            raise ZipRefused("zip_limit", f"{name!r} in the zip is {info.file_size:,} bytes; "
                                          f"the limit per file is {config.MAX_DOCUMENT_BYTES:,}")
        try:
            with zf.open(info) as f:
                body = f.read(config.MAX_DOCUMENT_BYTES + 1)    # sizes in a zip can lie; read with a cap
        except (zipfile.BadZipFile, zlib.error, NotImplementedError, RuntimeError, EOFError, OSError) as exc:
            raise ZipRefused("content", f"{name!r} in the zip cannot be unpacked: {exc}") from exc
        total += len(body)
        if len(body) > config.MAX_DOCUMENT_BYTES or total > config.MAX_ZIP_TOTAL_BYTES:
            raise ZipRefused("zip_limit", f"the zip unpacks to more than its declared sizes allow, at {name!r}")
        if sniff_kind(body) == "pdf":
            out.append((Member(index, name, len(body), "stored", sha256_of(body)), body))
        else:
            out.append((Member(index, name, len(body), "not_pdf"), None))
    return out


def _describe_body(data: bytes) -> str:
    head = data[:512].lower()
    if b"<html" in head or b"<!doctype html" in head:
        return "an HTML page"
    return f"{len(data):,} bytes starting {data[:12]!r}"


@dataclass
class DownloadResult:
    document_id: int
    company: str
    doc_type: str
    url: str
    status: str = "error"                 # stored | already_stored | error | not_sent
    kind: str | None = None               # pdf | zip
    size: int | None = None
    sha256: str | None = None
    members: list[Member] = field(default_factory=list)
    http_status: int | None = None
    error_kind: str | None = None
    error: str | None = None

    @property
    def refused_by_nse(self) -> bool:
        return self.error_kind == "http" and self.http_status in REFUSAL_HTTP_STATUSES


@dataclass
class BatchResult:
    results: list[DownloadResult]
    not_started: str | None = None        # why nothing was sent
    stopped: str | None = None            # why the rest of the batch was not sent


class BatchRefused(ValueError):
    """The request itself was refused (unknown document, too many documents). Nothing was sent."""


class DocumentDownloader:
    def __init__(self, fetcher, repo: DocsRepository, files: FileStore, *, now: Callable[[], datetime],
                 sleep: Callable[[float], None] = time.sleep, pause_s: float = config.DOWNLOAD_PAUSE_S,
                 monotonic: Callable[[], float] = time.monotonic):
        self.fetcher, self.repo, self.files = fetcher, repo, files
        self._now, self._sleep, self.pause_s, self._monotonic = now, sleep, pause_s, monotonic

    def gate(self) -> str | None:
        """Why no request may be sent to NSE now, or None if it may."""
        now = self._now()
        feeds = IpoRepository(self.repo.conn)
        for feed in config.IPO_FEEDS:
            paused = cooldown(feeds.recent_fetches(feed), now)
            if paused:
                return (f"NSE has been refusing the {feed} feed, which is paused until "
                        f"{_ist(paused.until)}; downloads wait as well")
        last = self.repo.recent_downloads(1)
        if last and is_refusal(last[0]):
            until = from_utc_iso(last[0]["started_at"]) + timedelta(hours=config.REFUSAL_WAIT_HOURS)
            if now < until:
                return (f"NSE refused a download (HTTP {last[0]['http_status']}) at "
                        f"{_ist(from_utc_iso(last[0]['started_at']))}; no new downloads until {_ist(until)}")
        return None

    def run(self, document_ids: list[int]) -> BatchResult:
        ids = list(dict.fromkeys(document_ids))
        if not ids:
            raise BatchRefused("no documents were named")
        if len(ids) > config.MAX_DOCUMENTS_PER_BATCH:
            raise BatchRefused(f"{len(ids)} documents asked for; one command downloads at most "
                               f"{config.MAX_DOCUMENTS_PER_BATCH}")
        docs = []
        for i in ids:
            doc = self.repo.document(i)
            if doc is None:
                raise BatchRefused(f"there is no document #{i} (see `docs list`)")
            docs.append(doc)
        if self.repo.close_abandoned_downloads(self._now()):
            self.repo.commit()
        results = {d["id"]: DownloadResult(d["id"], d["display_name"], d["doc_type"], d["url"]) for d in docs}
        to_send = []
        for d in docs:
            stored = self.repo.stored_file_for_document(d["id"])
            if stored is not None:
                r = results[d["id"]]
                r.status, r.kind, r.size, r.sha256 = "already_stored", stored["kind"], stored["size_bytes"], stored["sha256"]
            else:
                to_send.append(d)
        batch = BatchResult([results[i] for i in ids])
        if not to_send:
            return batch
        reason = self.gate()
        if reason:
            for d in to_send:
                results[d["id"]].status = "not_sent"
            batch.not_started = reason
            return batch
        for n, d in enumerate(to_send):
            if batch.stopped:
                results[d["id"]].status = "not_sent"
                continue
            if n:
                self._sleep(self.pause_s)
            r = self._download(d, results[d["id"]])
            if r.refused_by_nse:
                batch.stopped = (f"NSE refused {d['url'].rsplit('/', 1)[-1]} (HTTP {r.http_status}); the rest "
                                 f"were not sent, and no new downloads start for {config.REFUSAL_WAIT_HOURS} hour(s)")
        return batch

    def _download(self, doc, r: DownloadResult) -> DownloadResult:
        url = doc["url"]
        if not url.startswith(f"https://{config.DOCUMENT_HOST}/"):     # the registry's CHECK already ensures this
            raise RuntimeError(f"refusing a link outside {config.DOCUMENT_HOST}: {url}")
        download_id = self.repo.begin_download(doc["id"], url, self._now())
        self.repo.commit()
        started = self._monotonic()

        def fail(kind: str, message: str, http_status: int | None = None, size: int | None = None) -> DownloadResult:
            self.repo.rollback()
            r.status, r.error_kind, r.error, r.http_status = "error", kind, message, http_status
            self.repo.finish_download(download_id, self._now(), http_status=http_status, size=size,
                                      duration_ms=self._elapsed_ms(started), error_kind=kind, error=message)
            self.repo.commit()
            return r

        try:
            fetched = self.fetcher.get(url)
        except ResponseTooLarge as exc:
            return fail("size_limit", str(exc), exc.http_status)
        except FeedFetchError as exc:
            return fail("network" if exc.http_status in (None, 200) else "http", str(exc), exc.http_status)
        except Exception as exc:                                         # anything else the transport raises
            return fail("network", f"{type(exc).__name__}: {exc}")
        data, r.http_status = fetched.content, fetched.http_status
        kind = sniff_kind(data)
        if kind is None:
            return fail("content", f"expected a PDF or a zip; got {_describe_body(data)}", fetched.http_status,
                        len(data))
        members: list[tuple[Member, bytes | None]] = []
        if kind == "zip":
            try:
                members = unpack_zip(data)
            except ZipRefused as exc:
                return fail(exc.kind, str(exc), fetched.http_status, len(data))
        try:
            sha = self.files.put(data, kind)
            for m, body in members:
                if body is not None:
                    self.files.put(body, "pdf")
            now = self._now()
            file_id = self.repo.add_file(sha, len(data), kind, now)
            for m, body in members:
                member_file = self.repo.add_file(m.sha256, m.size_bytes, "pdf", now) if body is not None else None
                self.repo.add_zip_member(file_id, m, member_file, now)
            self.repo.finish_download(download_id, now, file_id=file_id, http_status=fetched.http_status,
                                      size=len(data), duration_ms=self._elapsed_ms(started))
            self.repo.commit()
        except StorageError as exc:
            return fail("storage", str(exc), fetched.http_status, len(data))
        except Exception as exc:
            return fail("storage", f"{type(exc).__name__}: {exc}", fetched.http_status, len(data))
        r.status, r.kind, r.size, r.sha256 = "stored", kind, len(data), sha
        r.members = [m for m, _ in members]
        return r

    def _elapsed_ms(self, started: float) -> int:
        return max(0, int((self._monotonic() - started) * 1000))


@dataclass
class ReadResult:
    sha256: str
    outcome: str
    page_count: int | None
    pages_with_text: int | None
    has_page_labels: bool
    error: str | None


def read_unread_pdfs(repo: DocsRepository, files: FileStore, *, now: Callable[[], datetime],
                     progress: Callable[[str], None] = lambda text: None) -> list[ReadResult]:
    """Read every stored PDF that has not been read yet; one transaction per file."""
    out = []
    for f in repo.unread_pdfs():
        progress(f"reading {f['sha256'][:12]}… ({f['size_bytes']:,} bytes)")
        try:
            reading = read_pdf(files.read(f["sha256"], "pdf"))
        except StorageError as exc:          # the stored file is missing or damaged: report it, record nothing
            out.append(ReadResult(f["sha256"], "missing", None, None, False, str(exc)))
            continue
        repo.add_reading(f["id"], reading, now())
        repo.commit()
        out.append(ReadResult(f["sha256"], reading.outcome, reading.page_count, reading.pages_with_text,
                              reading.has_page_labels, reading.error))
    return out


def _ist(dt: datetime) -> str:
    return dt.astimezone(config.EXCHANGE_TZ).strftime("%d-%b %H:%M IST")
