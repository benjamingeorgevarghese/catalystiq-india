"""Downloading IPO documents on request: allowlist, politeness, limits, zips, storage and logging.

Every test uses an in-memory database and a tmp_path file folder; no request ever reaches NSE.
"""
from __future__ import annotations

import os
import stat
import pytest

from catalystiq.collectors.nse_announcements.http_client import FeedFetchError, ResponseTooLarge
from catalystiq.ipo import config
from catalystiq.ipo.docs.fetch import BatchRefused, DocumentDownloader, ZipRefused, read_unread_pdfs, unpack_zip
from catalystiq.ipo.docs.store import DocsRepository, FileStore, sha256_of, sniff_kind
from catalystiq.ipo.watcher.run import IpoWatcher
from catalystiq.ipo.watcher.store import IpoRepository, utc_iso

from .conftest import CIRCULARS_URL, OFFER_URL, FakeFetcher
from .pdfs import make_pdf, make_zip

# Document numbers the 23:30 IST fixture feeds register (the same as in the real database).
DRAFT_ZIP, ADV_MEHTA, ADV_MILESTONE, ADV_INCRED, FP_SOCIAL = 1, 6, 7, 8, 9

PDF_A = make_pdf(["PRICE BAND: Rs 100 to Rs 110 per equity share", "Second page"])
PDF_B = make_pdf(["BID/OFFER OPENS ON MONDAY, DECEMBER 21, 2026"], labels=[(0, 0, "/r", 1)])


@pytest.fixture
def registry(ipo_db, real_feeds, clock):
    IpoWatcher(FakeFetcher(real_feeds), IpoRepository(ipo_db), now=clock).run()
    return ipo_db


def url(conn, document_id: int) -> str:
    return conn.execute("SELECT url FROM ipo_documents WHERE id=?", (document_id,)).fetchone()[0]


class Harness:
    def __init__(self, conn, root, clock, responses: dict[int, bytes | Exception]):
        self.conn, self.clock, self.sleeps = conn, clock, []
        self.fetcher = FakeFetcher({url(conn, i): body for i, body in responses.items()})
        self.repo = DocsRepository(conn)
        self.files = FileStore(root / "ipo_files")
        self.downloader = DocumentDownloader(self.fetcher, self.repo, self.files, now=clock,
                                             sleep=self.sleeps.append)

    def run(self, *ids):
        return self.downloader.run(list(ids))

    def rows(self, sql, *params):
        return self.conn.execute(sql, params).fetchall()


@pytest.fixture
def make(registry, tmp_path, clock):
    return lambda responses: Harness(registry, tmp_path, clock, responses)


def test_a_pdf_is_stored_unchanged_under_its_hash_and_the_attempt_is_logged(make, tmp_path):
    h = make({ADV_MEHTA: PDF_A})
    batch = h.run(ADV_MEHTA)
    r = batch.results[0]
    assert (r.status, r.kind, r.size, r.sha256) == ("stored", "pdf", len(PDF_A), sha256_of(PDF_A))
    path = tmp_path / "ipo_files" / f"{sha256_of(PDF_A)}.pdf"
    assert path.read_bytes() == PDF_A
    assert not os.stat(path).st_mode & (stat.S_IWUSR | stat.S_IWGRP | stat.S_IWOTH)       # read-only
    assert sorted(p.name for p in (tmp_path / "ipo_files").iterdir()) == [path.name]
    d = h.rows("SELECT * FROM ipo_downloads")[0]
    assert (d["document_id"], d["url"], d["status"], d["http_status"], d["bytes"]) == (
        ADV_MEHTA, url(h.conn, ADV_MEHTA), "ok", 200, len(PDF_A))
    f = h.rows("SELECT * FROM ipo_files WHERE id=?", d["file_id"])[0]
    assert (f["sha256"], f["size_bytes"], f["kind"]) == (sha256_of(PDF_A), len(PDF_A), "pdf")
    assert h.fetcher.calls == [url(h.conn, ADV_MEHTA)]


def test_a_stored_document_is_not_downloaded_again(make):
    h = make({ADV_MEHTA: PDF_A})
    h.run(ADV_MEHTA)
    again = h.run(ADV_MEHTA).results[0]
    assert (again.status, again.sha256) == ("already_stored", sha256_of(PDF_A))
    assert len(h.fetcher.calls) == 1 and len(h.rows("SELECT * FROM ipo_downloads")) == 1


def test_downloads_go_one_at_a_time_with_a_pause_between_them(make):
    h = make({ADV_MEHTA: PDF_A, ADV_MILESTONE: PDF_B, ADV_INCRED: make_pdf(["third"])})
    batch = h.run(ADV_MEHTA, ADV_MILESTONE, ADV_MILESTONE, ADV_INCRED)       # a repeated id is fetched once
    assert [r.status for r in batch.results] == ["stored"] * 3
    assert h.fetcher.calls == [url(h.conn, i) for i in (ADV_MEHTA, ADV_MILESTONE, ADV_INCRED)]
    assert h.sleeps == [config.DOWNLOAD_PAUSE_S] * 2 and config.DOWNLOAD_PAUSE_S == 5.0


def test_a_zip_is_stored_whole_and_its_pdfs_separately_without_using_their_names_as_paths(make, tmp_path):
    archive = make_zip({"Final DRHP/Part 1.pdf": PDF_A, "../../escape.pdf": PDF_B, "readme.txt": b"hello",
                        "folder/": None})
    h = make({DRAFT_ZIP: archive})
    r = h.run(DRAFT_ZIP).results[0]
    assert (r.status, r.kind) == ("stored", "zip")
    stored = sorted(p.name for p in (tmp_path / "ipo_files").iterdir())
    assert stored == sorted([f"{sha256_of(archive)}.zip", f"{sha256_of(PDF_A)}.pdf", f"{sha256_of(PDF_B)}.pdf"])
    assert not list(tmp_path.rglob("escape.pdf")) and not list(tmp_path.rglob("Part 1.pdf"))
    members = h.rows("SELECT member_index, member_name, outcome, file_id IS NOT NULL AS has_file "
                     "FROM ipo_zip_members ORDER BY member_index")
    assert [tuple(m) for m in members] == [(0, "Final DRHP/Part 1.pdf", "stored", 1), (1, "../../escape.pdf", "stored", 1),
                                           (2, "readme.txt", "not_pdf", 0), (3, "folder/", "folder", 0)]


@pytest.mark.parametrize("limit, value", [("MAX_ZIP_MEMBERS", 2), ("MAX_ZIP_TOTAL_BYTES", 1000),
                                          ("MAX_DOCUMENT_BYTES", 500)])
def test_a_zip_that_breaks_a_limit_is_refused_whole(make, tmp_path, monkeypatch, limit, value):
    archive = make_zip({"a.pdf": PDF_A, "b.pdf": PDF_B, "c.txt": b"x"})
    monkeypatch.setattr(config, limit, value)
    h = make({DRAFT_ZIP: archive})
    r = h.run(DRAFT_ZIP).results[0]
    assert (r.status, r.error_kind) == ("error", "zip_limit")
    assert not (tmp_path / "ipo_files").exists() and h.rows("SELECT * FROM ipo_files") == []
    d = h.rows("SELECT * FROM ipo_downloads")[0]
    assert (d["status"], d["error_kind"], d["bytes"], d["file_id"]) == ("error", "zip_limit", len(archive), None)


def test_a_zip_whose_sizes_lie_is_refused(monkeypatch):
    """A zip claiming tiny sizes passes the declared-size check, but is caught while unpacking:
    Python's zipfile stops at the declared size and the checksum then fails."""
    import zipfile
    archive = make_zip({"a.pdf": PDF_A})
    real_infolist = zipfile.ZipFile.infolist

    def lying_infolist(self):
        infos = real_infolist(self)
        for info in infos:
            info.file_size = 1
        return infos

    monkeypatch.setattr(zipfile.ZipFile, "infolist", lying_infolist)
    with pytest.raises(ZipRefused) as err:
        unpack_zip(archive)
    assert err.value.kind == "content" and "cannot be unpacked" in str(err.value)


def test_bodies_that_are_not_a_pdf_or_a_zip_are_not_stored(make, tmp_path):
    h = make({ADV_MEHTA: b"<!DOCTYPE html><html><body>Access Denied</body></html>",
              ADV_MILESTONE: b"PK\x03\x04 not really a zip"})
    html, broken = h.run(ADV_MEHTA, ADV_MILESTONE).results
    assert (html.status, html.error_kind) == ("error", "content") and "an HTML page" in html.error
    assert (broken.status, broken.error_kind) == ("error", "content") and "not a readable zip" in broken.error
    assert not (tmp_path / "ipo_files").exists()


def test_errors_are_logged_with_their_kind_and_the_batch_continues(make):
    h = make({ADV_MEHTA: FeedFetchError("HTTP 404", 404), ADV_MILESTONE: FeedFetchError("ConnectionError: offline"),
              ADV_INCRED: ResponseTooLarge("compressed body exceeds limit", 200), FP_SOCIAL: PDF_A})
    batch = h.run(ADV_MEHTA, ADV_MILESTONE, ADV_INCRED, FP_SOCIAL)
    assert [(r.status, r.error_kind, r.http_status) for r in batch.results] == [
        ("error", "http", 404), ("error", "network", None), ("error", "size_limit", 200), ("stored", None, 200)]
    assert batch.stopped is None and len(h.fetcher.calls) == 4
    assert [(d["status"], d["error_kind"]) for d in h.rows("SELECT * FROM ipo_downloads ORDER BY id")] == [
        ("error", "http"), ("error", "network"), ("error", "size_limit"), ("ok", None)]


def test_an_unexpected_transport_error_is_still_logged(make):
    h = make({ADV_MEHTA: RuntimeError("TooManyRedirects")})
    r = h.run(ADV_MEHTA).results[0]
    assert (r.status, r.error_kind) == ("error", "network") and "TooManyRedirects" in r.error
    assert h.rows("SELECT status FROM ipo_downloads")[0][0] == "error"


@pytest.mark.parametrize("code", [403, 429])
def test_a_refusal_stops_the_batch_and_no_new_batch_starts_for_an_hour(make, clock, code):
    h = make({ADV_MEHTA: FeedFetchError(f"HTTP {code}", code), ADV_MILESTONE: PDF_A, ADV_INCRED: PDF_B})
    batch = h.run(ADV_MEHTA, ADV_MILESTONE, ADV_INCRED)
    assert [r.status for r in batch.results] == ["error", "not_sent", "not_sent"]
    assert f"HTTP {code}" in batch.stopped and h.fetcher.calls == [url(h.conn, ADV_MEHTA)]
    clock.advance(minutes=59)
    later = h.run(ADV_MILESTONE)
    assert later.not_started and "no new downloads until" in later.not_started
    assert later.results[0].status == "not_sent" and len(h.fetcher.calls) == 1
    clock.advance(minutes=2)
    assert h.run(ADV_MILESTONE).results[0].status == "stored"


def test_nothing_is_sent_while_the_watcher_has_paused_a_feed(make, registry, real_feeds, clock):
    refusing = FakeFetcher({OFFER_URL: FeedFetchError("HTTP 403", 403), CIRCULARS_URL: real_feeds[CIRCULARS_URL]})
    for _ in range(3):
        clock.advance(minutes=15)
        IpoWatcher(refusing, IpoRepository(registry), now=clock).run()
    h = make({ADV_MEHTA: PDF_A})
    batch = h.run(ADV_MEHTA)
    assert "Offer_Documents feed" in batch.not_started and h.fetcher.calls == []
    assert h.rows("SELECT * FROM ipo_downloads") == []


def test_bad_requests_are_refused_before_anything_is_sent(make, monkeypatch):
    h = make({ADV_MEHTA: PDF_A})
    with pytest.raises(BatchRefused, match="no document #999"):
        h.run(ADV_MEHTA, 999)
    with pytest.raises(BatchRefused, match="no documents"):
        h.run()
    monkeypatch.setattr(config, "MAX_DOCUMENTS_PER_BATCH", 2)
    with pytest.raises(BatchRefused, match="at most 2"):
        h.run(ADV_MEHTA, ADV_MILESTONE, ADV_INCRED)
    assert h.fetcher.calls == [] and h.rows("SELECT * FROM ipo_downloads") == []


def test_an_abandoned_download_is_closed_by_the_next_batch(make, clock):
    h = make({ADV_MILESTONE: PDF_A})
    h.repo.begin_download(ADV_MEHTA, url(h.conn, ADV_MEHTA), clock())
    h.repo.commit()
    h.run(ADV_MILESTONE)
    first = h.rows("SELECT * FROM ipo_downloads ORDER BY id")[0]
    assert (first["status"], first["error_kind"]) == ("error", "abandoned")


def test_a_stored_file_that_no_longer_matches_its_name_is_left_alone(make, tmp_path):
    folder = tmp_path / "ipo_files"
    folder.mkdir()
    impostor = folder / f"{sha256_of(PDF_A)}.pdf"
    impostor.write_bytes(b"something else")
    h = make({ADV_MEHTA: PDF_A})
    r = h.run(ADV_MEHTA).results[0]
    assert (r.status, r.error_kind) == ("error", "storage") and "no longer matches" in r.error
    assert impostor.read_bytes() == b"something else"
    assert h.rows("SELECT * FROM ipo_files") == []


def test_every_stored_pdf_is_read_once(make, clock):
    locked = make_pdf(["secret"], password="s3cret")
    h = make({ADV_MEHTA: PDF_A, DRAFT_ZIP: make_zip({"x.pdf": PDF_B, "y.pdf": locked})})
    h.run(ADV_MEHTA, DRAFT_ZIP)
    results = read_unread_pdfs(h.repo, h.files, now=clock)
    assert sorted((x.sha256, x.outcome, x.page_count) for x in results) == sorted([
        (sha256_of(PDF_A), "text", 2), (sha256_of(PDF_B), "text", 1), (sha256_of(locked), "encrypted", None)])
    assert read_unread_pdfs(h.repo, h.files, now=clock) == []
    pages = h.rows("SELECT p.page_index, p.page_label, p.text FROM ipo_pages p JOIN ipo_readings r ON r.id = p.reading_id "
                   "JOIN ipo_files f ON f.id = r.file_id WHERE f.sha256 = ?", sha256_of(PDF_B))
    assert [tuple(p) for p in pages] == [(1, "i", "BID/OFFER OPENS ON MONDAY, DECEMBER 21, 2026")]


def test_a_missing_stored_file_is_reported_not_recorded(make, tmp_path, clock):
    h = make({ADV_MEHTA: PDF_A})
    h.run(ADV_MEHTA)
    path = tmp_path / "ipo_files" / f"{sha256_of(PDF_A)}.pdf"
    os.chmod(path, 0o644)
    path.unlink()
    results = read_unread_pdfs(h.repo, h.files, now=clock)
    assert [x.outcome for x in results] == ["missing"] and h.rows("SELECT * FROM ipo_readings") == []


def test_kinds_come_from_the_bytes_not_from_names():
    assert sniff_kind(PDF_A) == "pdf" and sniff_kind(b"junk\n" + PDF_A) == "pdf"     # header within 1024 bytes
    assert sniff_kind(make_zip({"a": b"x"})) == "zip"
    assert sniff_kind(b"<html>") is None and sniff_kind(b"") is None


def test_the_document_folder_is_always_beside_its_database(tmp_path):
    from catalystiq.ipo.docs.store import files_dir_for
    assert files_dir_for(tmp_path / "x" / "ipo.db") == (tmp_path / "x" / "ipo_files").resolve()
    assert files_dir_for(config.IPO_DB_PATH) == config.ROOT / "data" / "ipo_files"


def test_download_times_and_rows_use_the_clock(make, clock):
    h = make({ADV_MEHTA: PDF_A})
    clock.advance(hours=1)
    h.run(ADV_MEHTA)
    d = h.rows("SELECT started_at, finished_at FROM ipo_downloads")[0]
    assert d["started_at"] == d["finished_at"] == utc_iso(clock())
