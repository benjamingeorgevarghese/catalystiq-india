"""Company identity for the IPO module: name keys and ISINs.

Exact rules only, never fuzzy matching:
  * name_key()  - the key two names must share to count as the same company;
  * loose_key() - used only to *flag* near-misses for a human to review, never to merge;
  * ISINs       - taken only from a document's file name, only in the INE... (company
                  security) form, and only if the check digit is right.
"""
from __future__ import annotations

import re
import unicodedata
from urllib.parse import urlparse

_APOSTROPHES = ("'", "’", "‘", "`")
_WORD_MAP = {"LIMITED": "LTD", "PRIVATE": "PVT"}
_IGNORED_FOR_LOOSE = {"LTD", "PVT"}
_ISIN_CANDIDATE = re.compile(r"(?<![A-Z0-9])(INE[A-Z0-9]{8}[0-9])(?![A-Z0-9])")
_ISIN_SHAPE = re.compile(r"[A-Z]{2}[A-Z0-9]{9}[0-9]")


def name_key(name: str | None) -> str | None:
    """Upper case, apostrophes dropped, '&' -> AND, other punctuation -> space, LIMITED -> LTD.

    "Kwality Wall's (India) Limited" -> "KWALITY WALLS INDIA LTD"
    """
    if not name or not name.strip():
        return None
    text = unicodedata.normalize("NFKC", name).upper()
    for ch in _APOSTROPHES:
        text = text.replace(ch, "")
    text = text.replace("&", " AND ")
    words = [_WORD_MAP.get(w, w) for w in re.sub(r"[^A-Z0-9]+", " ", text).split()]
    return " ".join(words) or None


def loose_key(key: str) -> str:
    """name_key without spaces and without LTD/PVT: "SOCIAL WORTH TECHNOLOGIES LTD" -> "SOCIALWORTHTECHNOLOGIES"."""
    return "".join(w for w in key.split() if w not in _IGNORED_FOR_LOOSE)


def isin_is_valid(isin: str | None) -> bool:
    """ISO 6166 shape plus the Luhn check digit (letters count as 10..35)."""
    if not isin or not _ISIN_SHAPE.fullmatch(isin):
        return False
    digits = "".join(str(int(ch, 36)) for ch in isin)
    total = 0
    for i, ch in enumerate(reversed(digits)):
        d = int(ch)
        if i % 2 == 1:
            d *= 2
            if d > 9:
                d -= 9
        total += d
    return total % 10 == 0


def isin_candidates(link: str | None) -> list[str]:
    """INE... codes in the file-name part of a link, valid or not (the caller checks)."""
    if not link:
        return []
    filename = urlparse(link).path.rsplit("/", 1)[-1].upper()
    return _ISIN_CANDIDATE.findall(filename)
