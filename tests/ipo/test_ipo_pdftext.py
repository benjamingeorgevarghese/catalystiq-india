"""Reading a PDF's pages: text, labels and failures are recorded as they are, never guessed."""
from __future__ import annotations

import pypdf
import pytest

from catalystiq.ipo.docs import pdftext
from catalystiq.ipo.docs.pdftext import read_pdf

from .pdfs import make_pdf


def test_pages_keep_their_position_and_text():
    r = read_pdf(make_pdf(["PRICE BAND: Rs 100 to Rs 110\nper equity share", "Second page"]))
    assert (r.outcome, r.page_count, r.pages_with_text, r.has_page_labels) == ("text", 2, 2, False)
    assert [p.index for p in r.pages] == [1, 2]
    assert r.pages[0].text == "PRICE BAND: Rs 100 to Rs 110\nper equity share"


def test_labels_come_from_the_pdf_itself_or_stay_empty():
    labelled = read_pdf(make_pdf(["Cover", "Body", "Body"], labels=[(0, 0, "/r", 1), (1, 2, "/D", 1)]))
    assert labelled.has_page_labels and [p.label for p in labelled.pages] == ["i", "1", "2"]
    plain = read_pdf(make_pdf(["Cover", "Body"]))
    assert not plain.has_page_labels and [p.label for p in plain.pages] == [None, None]


def test_a_pdf_without_any_text_is_recorded_as_such():
    r = read_pdf(make_pdf(["", ""]))
    assert (r.outcome, r.page_count, r.pages_with_text) == ("no_text", 2, 0)


def test_blank_pages_inside_a_text_pdf_are_counted():
    r = read_pdf(make_pdf(["One", "", "Three"]))
    assert (r.outcome, r.page_count, r.pages_with_text) == ("text", 3, 2)
    assert not r.pages[1].has_text


def test_an_empty_password_is_opened_but_a_real_password_is_not_guessed():
    assert read_pdf(make_pdf(["Hello"], password="")).outcome == "text"
    locked = read_pdf(make_pdf(["Hello"], password="s3cret"))
    assert (locked.outcome, locked.pages, locked.page_count) == ("encrypted", (), None)
    assert locked.error == "the PDF needs a password"


def test_a_damaged_pdf_is_unreadable_with_its_error_kept():
    r = read_pdf(b"%PDF-1.4\n" + b"garbage " * 20)
    assert r.outcome == "unreadable" and r.error and r.page_count is None


def test_a_page_that_fails_makes_the_whole_reading_unreadable(monkeypatch):
    def boom(self, *a, **k):
        raise ValueError("bad content stream")

    monkeypatch.setattr(pypdf.PageObject, "extract_text", boom)
    r = read_pdf(make_pdf(["One", "Two"]))
    assert r.outcome == "unreadable" and r.error.startswith("page 1: ValueError")


def test_nul_characters_and_lone_surrogates_are_made_storable(monkeypatch):
    monkeypatch.setattr(pypdf.PageObject, "extract_text", lambda self, *a, **k: "a\x00b\ud800c")
    r = read_pdf(make_pdf(["x"]))
    assert r.pages[0].text == "ab?c"


def test_reader_version_names_the_library_and_the_logic():
    assert pdftext.reader_version() == f"{pypdf.__version__}+r{pdftext.READER_LOGIC_VERSION}"


@pytest.mark.parametrize("level_before", [0, 30])
def test_reading_does_not_leave_pypdf_logging_changed(level_before):
    import logging
    log = logging.getLogger("pypdf")
    log.setLevel(level_before)
    read_pdf(make_pdf(["x"]))
    assert log.level == level_before
