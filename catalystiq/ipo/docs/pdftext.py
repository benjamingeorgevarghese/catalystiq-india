"""Reading a PDF's text page by page, with pypdf. Nothing is guessed.

  * Each page keeps two numbers: its position in the PDF (1-based), and the page label
    the PDF itself declares (its /PageLabels, e.g. 'iv' or '12'). If the PDF declares no
    labels, the label is left empty rather than invented.
  * A page "has text" if pypdf finds any non-space character on it. A PDF in which no page
    has text is almost always a scan; it is recorded as 'no_text', never OCR'd or guessed.
  * A password-protected PDF is 'encrypted'. A PDF pypdf cannot parse, or any page whose
    text cannot be extracted, makes the whole reading 'unreadable', with the error kept.
  * The text is pypdf's, with two clean-ups so SQLite stores it faithfully: NUL
    characters are removed, and characters that cannot be encoded (lone surrogates)
    become '?'.

The reader version records both pypdf's version and this module's logic version, so a
change in either can be told apart in the database.
"""
from __future__ import annotations

import io
import logging
from contextlib import contextmanager
from dataclasses import dataclass
from typing import Iterator

import pypdf

READER = "pypdf"
READER_LOGIC_VERSION = 1


def reader_version() -> str:
    return f"{pypdf.__version__}+r{READER_LOGIC_VERSION}"


@dataclass(frozen=True)
class Page:
    index: int                  # 1-based position in the PDF
    label: str | None           # the PDF's own page label, if it declares labels
    text: str

    @property
    def has_text(self) -> bool:
        return any(not c.isspace() for c in self.text)


@dataclass(frozen=True)
class Reading:
    outcome: str                # text | no_text | encrypted | unreadable
    pages: tuple[Page, ...] = ()
    has_page_labels: bool = False
    error: str | None = None

    @property
    def page_count(self) -> int | None:
        return len(self.pages) if self.outcome in ("text", "no_text") else None

    @property
    def pages_with_text(self) -> int | None:
        return sum(p.has_text for p in self.pages) if self.outcome in ("text", "no_text") else None


def _clean(text: str) -> str:
    return text.replace("\x00", "").encode("utf-8", "replace").decode("utf-8")


@contextmanager
def _quiet_pypdf() -> Iterator[None]:
    """pypdf logs warnings about harmless PDF quirks; keep them out of the command's output."""
    log = logging.getLogger("pypdf")
    level = log.level
    log.setLevel(logging.ERROR)
    try:
        yield
    finally:
        log.setLevel(level)


def read_pdf(data: bytes) -> Reading:
    with _quiet_pypdf():
        try:
            reader = pypdf.PdfReader(io.BytesIO(data))
            if reader.is_encrypted:
                try:
                    opened = reader.decrypt("")             # many PDFs are 'encrypted' with an empty password
                except Exception as exc:                    # e.g. a cipher pypdf cannot handle
                    return Reading("encrypted", error=f"{type(exc).__name__}: {exc}")
                if not opened:
                    return Reading("encrypted", error="the PDF needs a password")
            has_labels = "/PageLabels" in reader.root_object
            labels = list(reader.page_labels) if has_labels else []
            pages = []
            for i, page in enumerate(reader.pages, start=1):
                try:
                    text = page.extract_text() or ""
                except Exception as exc:
                    return Reading("unreadable", error=f"page {i}: {type(exc).__name__}: {exc}")
                pages.append(Page(i, labels[i - 1] if i <= len(labels) else None, _clean(text)))
        except Exception as exc:
            return Reading("unreadable", error=f"{type(exc).__name__}: {exc}")
    if not pages:
        return Reading("unreadable", error="the PDF has no pages")
    outcome = "text" if any(p.has_text for p in pages) else "no_text"
    return Reading(outcome, tuple(pages), has_labels)
