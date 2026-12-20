"""Decide what each feed item is. Pure, versioned code: it never guesses.

Version 1 rules come from the real feeds as observed on 2026-12-15.

Offer_Documents
  * IPO filing: the description reads "<company> has filled <CODE> for its IPO". "filled" is
    NSE's own wording; "filed" is accepted too, in case NSE corrects it.
  * Codes seen so far: DP_DRHP (draft offer document), PROSP (prospectus), ADV (advertisement).
    Any other code is kept as "other_ipo_document" and flagged, so a later version can map
    it once its meaning is known.
  * Everything else with content (commercial-paper disclosures, trust deeds) is not_ipo.
Circulars
  * "Listing of Equity Shares of <company> (IPO|SME IPO)" -> a listing circular.
  * "Trade for Trade - <company> (IPO|SME IPO)" -> a trade-for-trade circular.
  * All other circulars are not_ipo. They are still stored, so a later version can re-read them.
Both feeds
  * An item with neither a title nor a link is malformed. NSE published one on 2026-12-15:
    an empty item whose description was " has filled  for its IPO ".
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import date
from urllib.parse import urlparse

from catalystiq.ipo import config

from .feed import FeedItem, pub_date_of
from .identity import isin_candidates, isin_is_valid, name_key

# Bump whenever a rule below changes. Old classifications are kept; new ones are added.
CLASSIFIER_VERSION = 1

DOC_CODES_V1 = {
    "DP_DRHP": "draft_offer_document",
    "PROSP": "prospectus",
    "ADV": "advertisement",
}
IPO_RELEVANCE = ("ipo_document", "ipo_circular")

_OFFER_RE = re.compile(r"^(?P<company>.+?)\s+has\s+fil{1,2}ed\s+(?P<code>[A-Za-z0-9_\-]+)\s+for\s+its\s+IPO$",
                       re.IGNORECASE)
_LISTING_RE = re.compile(r"^Listing of Equity Shares of (?P<company>.+?)\s*\((?P<board>SME IPO|IPO)\)$",
                         re.IGNORECASE)
_TFT_RE = re.compile(r"^Trade for Trade\s*-\s*(?P<company>.+?)\s*\((?P<board>SME IPO|IPO)\)$", re.IGNORECASE)


@dataclass(frozen=True)
class Flag:
    flag: str          # one of the values allowed by ipo_quality_flags.flag
    severity: str      # info | warning | error
    detail: dict


@dataclass(frozen=True)
class Classification:
    relevance: str                          # ipo_document | ipo_circular | not_ipo | malformed
    board: str = "unknown"                  # mainboard | sme | unknown
    doc_type_raw: str | None = None
    doc_type: str | None = None
    circular_kind: str | None = None        # listing | trade_for_trade
    company_name: str | None = None
    name_key: str | None = None
    isin: str | None = None
    pub_date: date | None = None
    reasons: tuple[str, ...] = ()
    flags: tuple[Flag, ...] = field(default=())


def _norm(text: str | None) -> str:
    return " ".join(text.split()) if text else ""


def official_document_link(link: str | None) -> bool:
    """True only for https links on NSE's archive host."""
    if not link:
        return False
    parsed = urlparse(link.strip())
    return parsed.scheme == "https" and parsed.hostname == config.DOCUMENT_HOST


def _pub_date(item: FeedItem) -> tuple[date | None, list[Flag]]:
    value = pub_date_of(item.pub_date_raw)
    if value is None and item.pub_date_raw:
        return None, [Flag("unparsed_pub_date", "info", {"pub_date_raw": item.pub_date_raw})]
    return value, []


def _malformed(item: FeedItem, pub_date: date | None, flags: list[Flag]) -> Classification:
    detail = {"description": item.description, "pub_date_raw": item.pub_date_raw}
    return Classification("malformed", pub_date=pub_date, reasons=("no title and no link",),
                          flags=tuple(flags) + (Flag("malformed_item", "warning", detail),))


def _link_flags(link: str | None) -> list[Flag]:
    if link and not official_document_link(link):
        return [Flag("unexpected_link_host", "warning", {"link": link})]
    return []


def classify_offer_document(item: FeedItem) -> Classification:
    pub_date, flags = _pub_date(item)
    title, link, desc = _norm(item.title), _norm(item.link), _norm(item.description)
    if not title and not link:
        return _malformed(item, pub_date, flags)
    m = _OFFER_RE.match(desc)
    if not m:
        return Classification("not_ipo", company_name=title or None, name_key=name_key(title),
                              pub_date=pub_date, reasons=("description is not an IPO filing",),
                              flags=tuple(flags))
    company = title or m["company"]
    reasons = ["description matches '<company> has filled <CODE> for its IPO'"]
    if title and name_key(title) != name_key(m["company"]):
        reasons.append(f"title and description name the company differently: {m['company']!r}")
    code = m["code"].upper()
    doc_type = DOC_CODES_V1.get(code)
    if doc_type is None:
        doc_type = "other_ipo_document"
        flags.append(Flag("unknown_document_code", "warning", {"code": code}))
        reasons.append(f"document code {code} is not known to classifier v{CLASSIFIER_VERSION}")

    isin = None
    candidates = isin_candidates(link)
    valid = sorted({c for c in candidates if isin_is_valid(c)})
    for bad in sorted({c for c in candidates if not isin_is_valid(c)}):
        flags.append(Flag("invalid_isin", "warning", {"candidate": bad, "link": link}))
    if len(valid) == 1:
        isin = valid[0]
        reasons.append("ISIN taken from the document's file name (check digit verified)")
    elif len(valid) > 1:
        flags.append(Flag("invalid_isin", "warning", {"ambiguous": valid, "link": link}))
    flags.extend(_link_flags(link))
    return Classification("ipo_document", doc_type_raw=code, doc_type=doc_type, company_name=company,
                          name_key=name_key(company), isin=isin, pub_date=pub_date,
                          reasons=tuple(reasons), flags=tuple(flags))


def classify_circular(item: FeedItem) -> Classification:
    pub_date, flags = _pub_date(item)
    title, link = _norm(item.title), _norm(item.link)
    if not title and not link:
        return _malformed(item, pub_date, flags)
    for kind, pattern in (("listing", _LISTING_RE), ("trade_for_trade", _TFT_RE)):
        m = pattern.match(title)
        if m:
            board = "sme" if m["board"].upper().startswith("SME") else "mainboard"
            flags.extend(_link_flags(link))
            return Classification("ipo_circular", board=board, circular_kind=kind,
                                  company_name=m["company"], name_key=name_key(m["company"]),
                                  pub_date=pub_date, reasons=(f"title matches the {kind} circular pattern",),
                                  flags=tuple(flags))
    return Classification("not_ipo", pub_date=pub_date, reasons=("not an IPO circular",), flags=tuple(flags))


CLASSIFIERS = {"Offer_Documents": classify_offer_document, "Circulars": classify_circular}


def classify(feed: str, item: FeedItem) -> Classification:
    classifier = CLASSIFIERS.get(feed)
    if classifier is None:
        raise ValueError(f"no classifier for feed {feed!r}")
    return classifier(item)
