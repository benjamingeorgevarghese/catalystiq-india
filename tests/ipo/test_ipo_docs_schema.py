"""i0002's own guarantees, enforced by SQLite itself: documents, files, pages and facts.

The test database is always at the latest schema. Since i0003, a rules fact also needs a
recorded run of its document and reading (tests/ipo/test_ipo_details.py covers that), so the
helpers here record one; the fact-provenance case uses an owner fact to reach i0002's own trigger."""
from __future__ import annotations

import sqlite3

import pytest

from catalystiq.ipo.db.migrations import i0001_watcher, i0002_documents, i0003_extraction_runs
from catalystiq.ipo.docs.pdftext import Page, Reading
from catalystiq.ipo.docs.store import DocsRepository, Member
from catalystiq.ipo.watcher.run import IpoWatcher
from catalystiq.ipo.watcher.store import IpoRepository

from .conftest import FakeFetcher

TS = "2026-12-18T01:00:00.000000+00:00"
SHA = "a" * 64
SHA2 = "b" * 64
ZIP_SHA = "c" * 64
ADV_MEHTA, ADV_MILESTONE, DRAFT_ZIP = 6, 7, 1          # issues 1 and 2; the draft zip has no issue
PAGE_TEXT = "BID/OFFER OPENS ON: MONDAY,\nDECEMBER 21, 2026\nPRICE BAND: Rs 100 TO Rs 110"


@pytest.fixture
def db(ipo_db, real_feeds, clock):
    IpoWatcher(FakeFetcher(real_feeds), IpoRepository(ipo_db), now=clock).run()
    return ipo_db


def _url(db, document_id):
    return db.execute("SELECT url FROM ipo_documents WHERE id=?", (document_id,)).fetchone()[0]


def _stored(db, clock, document_id=ADV_MEHTA, sha=SHA, text=PAGE_TEXT) -> tuple[int, int]:
    """A finished download of `document_id` as one PDF, read into one page. Returns (download_id, reading_id)."""
    repo = DocsRepository(db)
    download_id = repo.begin_download(document_id, _url(db, document_id), clock())
    file_id = repo.add_file(sha, 1000, "pdf", clock())
    repo.finish_download(download_id, clock(), file_id=file_id, http_status=200, size=1000)
    reading_id = repo.add_reading(file_id, Reading("text", (Page(1, "1", text),), True), clock())
    for version in (1, 2):
        _run(db, document_id, reading_id, version)
    return download_id, reading_id


def _run(db, document_id, reading_id, version=1):
    db.execute("""INSERT INTO ipo_extraction_runs (document_id, reading_id, extractor, extractor_version, ran_at,
                    pages_read, details_found) VALUES (?, ?, 'rules', ?, ?, 1, 0)""",
               (document_id, reading_id, version, TS))


def _fact(db, reading_id, **cols):
    values = {"issuer_id": 6, "issue_id": 1, "document_id": ADV_MEHTA, "reading_id": reading_id, "page_index": 1,
              "field": "bid_open_date", "value": "2026-12-21", "unit": "date", "value_raw": "DECEMBER 21, 2026",
              "quote": "BID/OFFER OPENS ON: MONDAY,\nDECEMBER 21, 2026", "check_status": "verified",
              "extractor": "rules", "extractor_version": 1, "rule": "bid_open.v1", "extracted_at": TS, **cols}
    return db.execute(f"INSERT INTO ipo_facts ({','.join(values)}) VALUES ({','.join('?' * len(values))})",
                      tuple(values.values())).lastrowid


def test_schema_shape(ipo_db):
    tables = {r[0] for r in ipo_db.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    assert tables == (i0001_watcher.EXPECTED_TABLES | i0002_documents.EXPECTED_TABLES
                      | i0003_extraction_runs.EXPECTED_TABLES | {"schema_migrations"})
    triggers = {r[0] for r in ipo_db.execute("SELECT name FROM sqlite_master WHERE type='trigger'")}
    assert len(i0002_documents.TRIGGERS) == len(i0002_documents.TRIGGER_NAMES) == 19
    assert i0002_documents.TRIGGER_NAMES <= triggers
    assert len(triggers) == (len(i0001_watcher.TRIGGERS) + len(i0002_documents.TRIGGERS)
                             + len(i0003_extraction_runs.TRIGGERS))
    sql = " ".join(r[0] for r in ipo_db.execute("SELECT sql FROM sqlite_master WHERE type='table'"))
    assert "WITHOUT ROWID" not in sql.upper()
    names = [r[0] for r in ipo_db.execute("SELECT name FROM sqlite_master WHERE type IN ('table','index','trigger') "
                                          "AND name NOT LIKE 'sqlite_%' AND name <> 'schema_migrations'")]
    assert all(n.startswith(("ipo_", "idx_ipo_")) for n in names)


def test_a_download_must_use_its_registered_document_s_own_url(db, clock):
    repo = DocsRepository(db)
    with pytest.raises(sqlite3.IntegrityError, match="registered document's own URL"):
        repo.begin_download(ADV_MEHTA, _url(db, ADV_MILESTONE), clock())          # another document's link
    with pytest.raises(sqlite3.IntegrityError, match="registered document's own URL"):
        repo.begin_download(ADV_MEHTA, "https://www.example.com/x.pdf", clock())    # (the CHECK on the host is a second guard)
    with pytest.raises(sqlite3.IntegrityError):
        repo.begin_download(999, "https://nsearchives.nseindia.com/x.pdf", clock())


def test_a_download_is_finished_once_and_then_frozen(db, clock):
    download_id, _ = _stored(db, clock)
    for sql in ("UPDATE ipo_downloads SET status='error', error_kind='http', file_id=NULL",
                "UPDATE ipo_downloads SET bytes=1", "DELETE FROM ipo_downloads"):
        with pytest.raises(sqlite3.IntegrityError, match="ipo_downloads"):
            db.execute(sql)
    running = DocsRepository(db).begin_download(ADV_MILESTONE, _url(db, ADV_MILESTONE), clock())
    with pytest.raises(sqlite3.IntegrityError, match="identity fields are immutable"):
        db.execute("UPDATE ipo_downloads SET started_at=? WHERE id=?", ("2026-12-18T02:00:00.000000+00:00", running))
    with pytest.raises(sqlite3.IntegrityError, match="CHECK constraint"):         # ok needs a file
        db.execute("UPDATE ipo_downloads SET status='ok', finished_at=? WHERE id=?", (TS, running))


def test_files_are_immutable_and_well_formed(db, clock):
    repo = DocsRepository(db)
    file_id = repo.add_file(SHA, 10, "pdf", clock())
    assert repo.add_file(SHA, 10, "pdf", clock()) == file_id                     # the same bytes: one row
    for sql in ("UPDATE ipo_files SET size_bytes=11", "DELETE FROM ipo_files"):
        with pytest.raises(sqlite3.IntegrityError, match="ipo_files"):
            db.execute(sql)
    for sha, kind in (("A" * 64, "pdf"), ("a" * 63, "pdf"), (SHA2, "html")):
        with pytest.raises(sqlite3.IntegrityError, match="CHECK constraint"):
            repo.add_file(sha, 10, kind, clock())


def test_zip_members_belong_to_a_zip_and_only_pdfs_are_stored(db, clock):
    repo = DocsRepository(db)
    zip_id = repo.add_file(ZIP_SHA, 100, "zip", clock())
    pdf_id = repo.add_file(SHA, 10, "pdf", clock())
    repo.add_zip_member(zip_id, Member(0, "a.pdf", 10, "stored", SHA), pdf_id, clock())
    with pytest.raises(sqlite3.IntegrityError, match="members belong to a zip"):
        repo.add_zip_member(pdf_id, Member(0, "a.pdf", 10, "stored", SHA), pdf_id, clock())
    with pytest.raises(sqlite3.IntegrityError, match="members belong to a zip"):
        repo.add_zip_member(zip_id, Member(1, "nested.zip", 100, "stored"), zip_id, clock())
    with pytest.raises(sqlite3.IntegrityError, match="CHECK constraint"):          # stored needs a file
        repo.add_zip_member(zip_id, Member(2, "b.pdf", 10, "stored"), None, clock())
    for sql in ("UPDATE ipo_zip_members SET member_name='x'", "DELETE FROM ipo_zip_members"):
        with pytest.raises(sqlite3.IntegrityError, match="ipo_zip_members"):
            db.execute(sql)


def test_readings_are_of_pdfs_and_pages_fit_their_reading(db, clock):
    repo = DocsRepository(db)
    zip_id = repo.add_file(ZIP_SHA, 100, "zip", clock())
    with pytest.raises(sqlite3.IntegrityError, match="only PDF files are read"):
        repo.add_reading(zip_id, Reading("text", (Page(1, None, "x"),)), clock())
    pdf_id = repo.add_file(SHA, 10, "pdf", clock())
    locked = repo.add_reading(pdf_id, Reading("encrypted", error="the PDF needs a password"), clock())
    with pytest.raises(sqlite3.IntegrityError, match="outside its reading"):
        db.execute("INSERT INTO ipo_pages VALUES (?, 1, NULL, 'x')", (locked,))
    other = repo.add_file(SHA2, 10, "pdf", clock())
    reading = repo.add_reading(other, Reading("text", (Page(1, None, "x"), Page(2, None, ""))), clock())
    with pytest.raises(sqlite3.IntegrityError, match="outside its reading"):
        db.execute("INSERT INTO ipo_pages VALUES (?, 3, NULL, 'x')", (reading,))
    for sql in ("UPDATE ipo_pages SET text='edited'", "DELETE FROM ipo_pages", "UPDATE ipo_readings SET error='x'",
                "DELETE FROM ipo_readings"):
        with pytest.raises(sqlite3.IntegrityError, match="ipo_pages|ipo_readings"):
            db.execute(sql)


@pytest.mark.parametrize("cols", [
    {"outcome": "text", "page_count": 2, "pages_with_text": 0, "has_page_labels": 0},      # text needs text
    {"outcome": "no_text", "page_count": 2, "pages_with_text": 1, "has_page_labels": 0},
    {"outcome": "text", "page_count": 2, "pages_with_text": 3, "has_page_labels": 0},
    {"outcome": "unreadable"},                                                              # needs its error
    {"outcome": "encrypted", "error": "x", "page_count": 1},                              # no pages without a text layer
    {"outcome": "unreadable", "error": "x", "has_page_labels": 0},
    {"outcome": "text", "page_count": 1, "pages_with_text": 1},                             # labels must be recorded
])
def test_reading_outcomes_are_consistent(db, clock, cols):
    file_id = DocsRepository(db).add_file(SHA, 10, "pdf", clock())
    values = {"file_id": file_id, "reader": "pypdf", "reader_version": "7.4.1+r1", "read_at": TS, **cols}
    with pytest.raises(sqlite3.IntegrityError, match="CHECK constraint"):
        db.execute(f"INSERT INTO ipo_readings ({','.join(values)}) VALUES ({','.join('?' * len(values))})",
                   tuple(values.values()))


def test_a_verified_fact_must_quote_its_page_exactly(db, clock):
    _, reading = _stored(db, clock)
    _fact(db, reading)
    with pytest.raises(sqlite3.IntegrityError, match="quote its page exactly"):
        _fact(db, reading, field="price_band_low", value="100", unit="inr_per_share", value_raw="100",
              quote="PRICE BAND: Rs 100 TO Rs 120")                                     # not on the page
    with pytest.raises(sqlite3.IntegrityError, match="quote its page exactly"):
        _fact(db, reading, field="price_band_low", value="100", unit="inr_per_share", value_raw="100",
              quote="PRICE BAND: Rs 100", page_index=2)                                 # no such page
    with pytest.raises(sqlite3.IntegrityError, match="quote its page exactly"):        # whitespace must be the page's
        _fact(db, reading, field="bid_open_date", value="2026-12-22", quote="MONDAY, DECEMBER 21, 2026")
    _fact(db, reading, field="price_band_high", value="120", unit="inr_per_share", value_raw="120",
          quote="Rs 100 TO Rs 120", check_status="unverified", check_detail="the quote is not on the cited page")


def test_the_value_must_be_inside_its_quote(db, clock):
    _, reading = _stored(db, clock)
    with pytest.raises(sqlite3.IntegrityError, match="CHECK constraint"):
        _fact(db, reading, value_raw="DECEMBER 22, 2026")


@pytest.mark.parametrize("cols", [
    {"value": "21-12-2026"},                                                    # dates are ISO
    {"field": "price_band_low", "unit": "inr_per_share", "value": "1,00", "value_raw": "100",
     "quote": "PRICE BAND: Rs 100"},                                           # numbers have no separators
    {"field": "price_band_low", "unit": "inr_per_share", "value": "100.", "value_raw": "100",
     "quote": "PRICE BAND: Rs 100"},
    {"field": "Bid Open"},                                                     # snake_case names
    {"unit": "Date"},
    {"rule": None},                                                            # rules facts name their rule
    {"extractor": "claude", "rule": None},                                     # Claude facts name model and prompt
    {"extractor": "claude", "rule": None, "model": "m"},
    {"model": "m"},                                                            # only Claude facts name a model
    {"check_status": "unverified"},                                            # unverified says why
    {"check_detail": "fine"},                                                  # verified has no complaint
    {"quote": "x" * 1001},
])
def test_fact_formats_are_enforced(db, clock, cols):
    _, reading = _stored(db, clock)
    with pytest.raises(sqlite3.IntegrityError):
        _fact(db, reading, **cols)


def test_a_fact_must_come_from_a_file_of_its_own_document_and_issue(db, clock):
    _, mehta = _stored(db, clock)
    _, milestone = _stored(db, clock, ADV_MILESTONE, SHA2)
    with pytest.raises(sqlite3.IntegrityError, match="file of its own document"):
        _fact(db, milestone, extractor="owner", rule=None)       # Mehta's document, Milestone's file
    with pytest.raises(sqlite3.IntegrityError, match="belong to a recorded run"):
        _fact(db, milestone)                                     # (a rules fact is refused before that)
    with pytest.raises(sqlite3.IntegrityError, match="file of its own document"):
        _fact(db, mehta, issue_id=2)                             # Mehta's file under Milestone's issue
    with pytest.raises(sqlite3.IntegrityError, match="file of its own document"):
        _fact(db, mehta, issuer_id=7)
    _fact(db, mehta)


def test_a_fact_may_cite_a_pdf_inside_its_document_s_zip(db, clock):
    repo = DocsRepository(db)
    download_id = repo.begin_download(DRAFT_ZIP, _url(db, DRAFT_ZIP), clock())
    zip_id = repo.add_file(ZIP_SHA, 100, "zip", clock())
    pdf_id = repo.add_file(SHA, 10, "pdf", clock())
    repo.add_zip_member(zip_id, Member(0, "drhp.pdf", 10, "stored", SHA), pdf_id, clock())
    repo.finish_download(download_id, clock(), file_id=zip_id, http_status=200, size=100)
    reading = repo.add_reading(pdf_id, Reading("text", (Page(1, None, PAGE_TEXT),)), clock())
    issuer = db.execute("SELECT issuer_id FROM ipo_documents WHERE id=?", (DRAFT_ZIP,)).fetchone()[0]
    _run(db, DRAFT_ZIP, reading)
    _fact(db, reading, document_id=DRAFT_ZIP, issuer_id=issuer, issue_id=None)


def test_facts_are_append_only_and_deduplicated(db, clock):
    _, reading = _stored(db, clock)
    _fact(db, reading)
    with pytest.raises(sqlite3.IntegrityError, match="UNIQUE"):
        _fact(db, reading)
    _fact(db, reading, extractor_version=2)                      # a new extractor version adds rows
    for sql in ("UPDATE ipo_facts SET value='2026-12-22'", "DELETE FROM ipo_facts"):
        with pytest.raises(sqlite3.IntegrityError, match="facts are append-only|ipo_facts"):
            db.execute(sql)
