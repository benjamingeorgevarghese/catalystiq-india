"""The page-reference rule in code: a quote counts only if it is on the page it cites.

Matching ignores two kinds of difference and nothing else:
  * whitespace: line breaks, tabs and runs of spaces all count as one space;
  * Unicode presentation forms (NFKC): a ligature 'ﬁ' matches 'fi', and a no-break space
    matches a space.
Matching is case-sensitive and exact in every other way. There is no other fuzziness.

When a quote is found, the text that gets stored is the page's own text for that span,
character for character. The database then re-checks every verified fact with a plain
substring test (trigger ipo_facts_verified_quote).
"""
from __future__ import annotations

import unicodedata
from dataclasses import dataclass

MAX_QUOTE_CHARS = 1000          # the same limit as the ipo_facts.quote CHECK


@dataclass(frozen=True)
class Normalized:
    text: str                   # whitespace collapsed, NFKC applied, stripped
    origin: tuple[int, ...]     # origin[i]: index in the original text of the character that produced text[i]


def normalize(text: str) -> Normalized:
    chars: list[str] = []
    origin: list[int] = []
    pending_space: int | None = None       # index of the first whitespace character of a run
    for i, ch in enumerate(text):
        for c in unicodedata.normalize("NFKC", ch):
            if c.isspace():
                if pending_space is None:
                    pending_space = i
                continue
            if pending_space is not None and chars:            # leading whitespace is dropped
                chars.append(" ")
                origin.append(pending_space)
            pending_space = None
            chars.append(c)
            origin.append(i)
    return Normalized("".join(chars), tuple(origin))


def original_span(norm: Normalized, start: int, end: int, original: str) -> str:
    """The original text that produced norm.text[start:end] (end exclusive, end > start)."""
    return original[norm.origin[start]:norm.origin[end - 1] + 1]


@dataclass(frozen=True)
class QuoteCheck:
    found: bool
    page_text_span: str | None      # the page's own text for the quote, when found
    detail: str | None              # why it was not found


def check_quote(quote: str, page_text: str | None) -> QuoteCheck:
    """Is `quote` on this page? `page_text` None means the cited page does not exist."""
    q = normalize(quote).text
    if not q:
        return QuoteCheck(False, None, "the quote is empty")
    if page_text is None:
        return QuoteCheck(False, None, "the cited page does not exist")
    page = normalize(page_text)
    at = page.text.find(q)
    if at < 0:
        return QuoteCheck(False, None, "the quote is not on the cited page")
    span = original_span(page, at, at + len(q), page_text)
    if len(span) > MAX_QUOTE_CHARS:
        return QuoteCheck(False, None, f"the quote is longer than {MAX_QUOTE_CHARS} characters")
    return QuoteCheck(True, span, None)


def pages_containing(quote: str, pages: dict[int, str]) -> list[int]:
    """Page numbers whose text contains the quote (for reporting a quote that cites the wrong page)."""
    q = normalize(quote).text
    return [n for n, text in sorted(pages.items()) if q and q in normalize(text).text]
