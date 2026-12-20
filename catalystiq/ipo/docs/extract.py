"""Issue details read from stored documents by fixed rules (phase I2, step B). No AI.

Each rule is a pattern over a page's text, written against the wording NSE documents
actually use. They were checked on 18-Dec-2026 against four basis-of-allotment notices and
two final prospectuses. Matching ignores line breaks, runs of spaces, presentation forms
(NFKC) and letter case, and nothing else.

For every detail:
  * the stored quote is the page's own text for the whole match, character for character;
  * the stored raw value is the page's own text for the number or date;
  * the quote goes through the same page check as every fact (quotes.check_quote), and the
    database checks it again (trigger ipo_facts_verified_quote).

Nothing is inferred:
  * Placeholders such as '[●]' match no rule.
  * Amounts are scaled only by the unit the page states ('million', 'crore', 'lakh').
  * When two values are found for one detail, both are kept. The views show them as a
    conflict and use neither.

The rules read only the first FRONT_PAGES pages of a document: the cover pages, the summary
and the definitions, where these details are stated for this issue. Later sections also
describe other companies' issues (for example the lead managers' track record), and those
must never be taken for this one.

Wording not yet covered, because no stored document uses it yet: price-band adverts
published before an issue opens, red herring prospectuses, and SME issues.
"""
from __future__ import annotations

import re
import sqlite3
from dataclasses import dataclass
from datetime import date, datetime
from decimal import Decimal, InvalidOperation
from typing import Callable, Iterable

from catalystiq.ipo.watcher.store import utc_iso

from .quotes import MAX_QUOTE_CHARS, check_quote, normalize, original_span

EXTRACTOR = "rules"
EXTRACTOR_VERSION = 1
FRONT_PAGES = 30


@dataclass(frozen=True)
class Field:
    name: str
    unit: str           # inr | inr_per_share | shares | date | board
    label: str


FIELDS: dict[str, Field] = {f.name: f for f in (
    Field("board", "board", "Board"),
    Field("price_band_low", "inr_per_share", "Price band, lowest"),
    Field("price_band_high", "inr_per_share", "Price band, highest"),
    Field("offer_price", "inr_per_share", "Offer price (final)"),
    Field("anchor_offer_price", "inr_per_share", "Anchor offer price"),
    Field("face_value", "inr_per_share", "Face value"),
    Field("min_bid_lot", "shares", "Minimum bid lot"),
    Field("anchor_bid_date", "date", "Anchor bidding date"),
    Field("bid_open_date", "date", "Bids open"),
    Field("bid_close_date", "date", "Bids close"),
    Field("listing_date", "date", "Trading starts"),
    Field("offer_shares", "shares", "Offer size, shares"),
    Field("offer_amount", "inr", "Offer size, amount"),
    Field("fresh_issue_shares", "shares", "Fresh issue, shares"),
    Field("fresh_issue_amount", "inr", "Fresh issue, amount"),
    Field("ofs_shares", "shares", "Offer for sale, shares"),
    Field("ofs_amount", "inr", "Offer for sale, amount"),
)}

# ---------------------------------------------------------------- pattern pieces (all grouped)
RUPEE = r"(?:₹|`|Rs\.?|INR)\s?"          # some PDFs print the rupee sign as a backtick
NUM = r"(?:\d{1,3}(?:,\d{2,3})+(?:\.\d+)?|\d+(?:\.\d+)?)"      # 3,42,47,291 / 43,918,915 / 222.00
FOOT = r"[*^#†]*"                         # footnote marks printed after a figure
SCALE = r"(?:million|crores?|lakhs?|billion)"
_MONTHS = ("january", "february", "march", "april", "may", "june", "july", "august", "september",
           "october", "november", "december")
_MONTH = "|".join(_MONTHS)
DATE = (r"(?:(?:monday|tuesday|wednesday|thursday|friday|saturday|sunday),?\s)?"
        rf"(?:(?P<m1>{_MONTH})\s(?P<d1>\d{{1,2}})(?:st|nd|rd|th)?,?\s(?P<y1>\d{{4}})"
        rf"|(?P<d2>\d{{1,2}})(?:st|nd|rd|th)?\s(?P<m2>{_MONTH}),?\s(?P<y2>\d{{4}}))")
SEBI_ICDR = (r"(?:sebi icdr regulations|securities and exchange board of india \(issue of capital and "
             r"disclosure requirements\) regulations,?(?: 2018)?)")
_SCALES = {"million": Decimal(10) ** 6, "billion": Decimal(10) ** 9, "crore": Decimal(10) ** 7,
           "crores": Decimal(10) ** 7, "lakh": Decimal(10) ** 5, "lakhs": Decimal(10) ** 5}


def canonical(d: Decimal) -> str:
    """Plain decimal text, no exponent or trailing zeros: 222.00 -> '222', 0.50 -> '0.5'."""
    text = format(d, "f")
    return text.rstrip("0").rstrip(".") if "." in text else text


def number(raw: str) -> Decimal:
    return Decimal(raw.replace(",", ""))


def date_of(m: re.Match) -> date:
    month = (m.group("m1") or m.group("m2")).lower()
    day = int(m.group("d1") or m.group("d2"))
    year = int(m.group("y1") or m.group("y2"))
    return date(year, _MONTHS.index(month) + 1, day)


@dataclass(frozen=True)
class Value:
    field: str
    value: str
    group: str            # the match group holding the page's own text for the value


@dataclass(frozen=True)
class Rule:
    id: str
    pattern: re.Pattern
    produce: Callable[[re.Match], list[Value]]
    max_page: int = FRONT_PAGES


def _rule(rule_id: str, pattern: str, produce, max_page: int = FRONT_PAGES) -> Rule:
    return Rule(rule_id, re.compile(pattern, re.IGNORECASE), produce, max_page)


def _price(field: str, group: str = "v"):
    return lambda m: [Value(field, canonical(number(m.group(group))), group)]


def _shares_amount(shares_field: str, amount_field: str):
    def produce(m):
        amount = number(m.group("amount")) * _SCALES[m.group("scale").lower()]
        return [Value(shares_field, canonical(number(m.group("shares"))), "shares"),
                Value(amount_field, canonical(amount), "amount")]
    return produce


def _date(field: str):
    def produce(m):
        try:
            return [Value(field, date_of(m).isoformat(), "date")]
        except ValueError:                       # an impossible date, e.g. 31 February: no detail
            return []
    return produce


def _band(m):
    low, high = number(m.group("low")), number(m.group("high"))
    if not 0 < low <= high:
        return []
    return [Value("price_band_low", canonical(low), "low"), Value("price_band_high", canonical(high), "high")]


def _lot(m):
    lot, multiple = number(m.group("v")), number(m.group("v2"))
    return [Value("min_bid_lot", canonical(lot), "v")] if lot == multiple and lot > 0 else []


def _board(word: str):
    return lambda m: [Value("board", word, "w")]


_D = f"(?P<date>{DATE})"
RULES: list[Rule] = [
    # 'INITIAL PUBLIC OFFERING OF EQUITY SHARES ON THE MAIN BOARD OF BSE LIMITED ...'
    _rule("board.main_board.v1", r"\b(?:on|listed on) the (?P<w>main ?board)(?: platform)? of\b",
          _board("mainboard"), max_page=5),
    # 'in accordance with Regulation 6(1) of the SEBI ICDR Regulations': Regulation 6 is the
    # main-board eligibility rule (Chapter II); SME issues use Chapter IX instead.
    _rule("board.icdr_regulation_6.v1",
          rf"(?:in accordance with|pursuant to|in compliance with) regulation (?P<w>6\s?\([12]\)) of the {SEBI_ICDR}",
          _board("mainboard"), max_page=5),
    # 'Price band of a minimum price of ₹170 per Equity Share (i.e., the Floor Price) and the
    #  maximum price of ₹179 per Equity Share'
    _rule("price_band.min_max.v1",
          rf"price band of a minimum price of {RUPEE}(?P<low>{NUM}) per equity share\s?"
          rf"\((?:i\.e\.,?\s)?(?:the\s)?floor price\)\s?and (?:the )?maximum price of {RUPEE}(?P<high>{NUM}) "
          r"per equity share", _band),
    # 'OFFER PRICE: `222 PER EQUITY SHARE' (not the anchor investors' price)
    _rule("offer_price.label.v1", rf"(?<!anchor investor )\boffer price\s?:\s?{RUPEE}(?P<v>{NUM}){FOOT} per equity share",
          _price("offer_price")),
    # 'AT A PRICE OF ₹179 PER EQUITY SHARE (INCLUDING A SHARE PREMIUM OF ₹174 PER EQUITY SHARE) ("OFFER PRICE")'
    _rule("offer_price.cover.v1",
          rf"at a price of {RUPEE}(?P<v>{NUM}){FOOT} per equity share (?:\(including a (?:share )?premium of "
          rf"{RUPEE}{NUM}{FOOT} per equity share\) )?\(\s?[“\"]?offer price[”\"]?\s?\)", _price("offer_price")),
    # 'ANCHOR INVESTOR OFFER PRICE: ₹130 PER EQUITY SHARE'
    _rule("anchor_offer_price.label.v1",
          rf"anchor investor offer price\s?:\s?{RUPEE}(?P<v>{NUM}){FOOT} per equity share", _price("anchor_offer_price")),
    # 'THE FACE VALUE OF THE EQUITY SHARES IS ₹5 EACH'
    _rule("face_value.statement.v1",
          rf"the face value of (?:the |each )?equity shares? (?:of our company )?is {RUPEE}(?P<v>{NUM}) each",
          _price("face_value")),
    # 'OFFER PRICE: ₹130 PER EQUITY SHARE OF FACE VALUE OF ₹10 EACH'
    _rule("face_value.offer_price.v1",
          rf"offer price\s?:\s?{RUPEE}{NUM}{FOOT} per equity share of face value of {RUPEE}(?P<v>{NUM}) each",
          _price("face_value")),
    # 'Bid Lot 83 Equity Shares of face value of ₹5 each and in multiples of 83 Equity Shares'
    _rule("min_bid_lot.definition.v1",
          rf"\bbid lot (?P<v>{NUM}) equity shares\b(?:(?!\bbid lot\b)[^.]){{0,60}}?and in multiples of "
          rf"(?P<v2>{NUM}) equity shares", _lot),
    # 'ANCHOR INVESTOR BIDDING DATE Wednesday, December 9, 2026' and the adverts' variants
    _rule("anchor_bid_date.v1",
          r"anchor investor (?:bidding date(?: opened and closed on)?|bid/\s?(?:offer|issue) "
          rf"(?:opened and closed on|opens and closes on|date|period)){FOOT}\s?:?\s?{_D}", _date("anchor_bid_date")),
    # 'BID/OFFER OPENED ON Thursday, December 10, 2026' (not the anchor investors' date)
    _rule("bid_open_date.v1",
          rf"(?<!investor )\b(?:bid/\s?(?:offer|issue)|issue|offer) (?:opened|opens) on{FOOT}\s?:?\s?{_D}",
          _date("bid_open_date")),
    _rule("bid_close_date.v1",
          rf"(?<!investor )\b(?:bid/\s?(?:offer|issue)|issue|offer) (?:closed|closes) on{FOOT}\s?:?\s?{_D}",
          _date("bid_close_date")),
    # 'the trading of the Equity Shares will commence on December 16, 2026'
    _rule("listing_date.trading_commences.v1",
          rf"trading (?:of the equity shares )?(?:is expected to|will|shall) commence on\s?{_D}", _date("listing_date")),
    # 'INITIAL PUBLIC OFFERING OF 79,263,290*^ EQUITY SHARES ... AGGREGATING TO ₹ 14,183.93*^ MILLION'
    _rule("offer.cover.v1",
          rf"initial public offer(?:ing)? of (?:up to )?(?P<shares>{NUM}){FOOT} equity shares\b"
          rf"(?:(?!aggregating).){{0,400}}?aggregating (?:to|up to) {RUPEE}(?P<amount>{NUM}){FOOT}\s?(?P<scale>{SCALE})",
          _shares_amount("offer_shares", "offer_amount")),
    # 'A FRESH ISSUE OF 41,922,890^* EQUITY SHARES OF FACE VALUE OF ₹5 EACH AGGREGATING TO ₹7,500 MILLION'
    _rule("fresh_issue.cover.v1",
          rf"fresh issue of (?:up to )?(?P<shares>{NUM}){FOOT} equity shares (?:of face value(?: of)?\s?{RUPEE}{NUM} each )?"
          rf"aggregating (?:to|up to) {RUPEE}(?P<amount>{NUM}){FOOT}\s?(?P<scale>{SCALE})",
          _shares_amount("fresh_issue_shares", "fresh_issue_amount")),
    # 'AND AN OFFER FOR SALE OF 37,340,400* EQUITY SHARES ... AGGREGATING TO ₹6,683.93 MILLION'
    # ('and an offer for sale of' is the total; each seller's own part is worded differently)
    _rule("ofs.cover.v1",
          rf"\band an offer for sale of (?:up to )?(?P<shares>{NUM}){FOOT} equity shares "
          rf"(?:of face value(?: of)?\s?{RUPEE}{NUM} each )?(?:\(\s?[“\"]?offered shares[”\"]?\s?\) )?"
          rf"aggregating (?:to|up to) {RUPEE}(?P<amount>{NUM}){FOOT}\s?(?P<scale>{SCALE})",
          _shares_amount("ofs_shares", "ofs_amount")),
]


@dataclass(frozen=True)
class Found:
    field: str
    value: str
    unit: str
    value_raw: str        # the page's own text for the value
    quote: str            # the page's own text for the whole match
    page_index: int
    rule: str


def find_details(pages: Iterable[tuple[int, str]]) -> list[Found]:
    """Every detail the rules find, in page order. Each (field, value) is kept once, at its first page."""
    found: list[Found] = []
    seen: set[tuple[str, str]] = set()
    for index, text in pages:
        if index > FRONT_PAGES or not text:
            continue
        norm = normalize(text)
        for rule in RULES:
            if index > rule.max_page:
                continue
            for m in rule.pattern.finditer(norm.text):
                try:
                    values = rule.produce(m)
                except (InvalidOperation, KeyError, ValueError):
                    continue
                for v in values:
                    if (v.field, v.value) in seen:
                        continue
                    quote = original_span(norm, m.start(), m.end(), text)
                    if len(quote) > MAX_QUOTE_CHARS:
                        continue
                    seen.add((v.field, v.value))
                    raw = original_span(norm, m.start(v.group), m.end(v.group), text)
                    found.append(Found(v.field, v.value, FIELDS[v.field].unit, raw, quote, index, rule.id))
    return found


# ---------------------------------------------------------------- runs: reading stored pages
@dataclass(frozen=True)
class RunResult:
    document_id: int
    reading_id: int
    pages_read: int
    details_found: int
    unverified: int


def pending(conn: sqlite3.Connection, document_ids: list[int] | None = None) -> list[sqlite3.Row]:
    """(document, reading) pairs the current rules have not read yet: the latest text reading of
    every PDF each successfully downloaded document has, directly or inside its zip."""
    where, params = "", ()
    if document_ids is not None:
        where, params = f"AND d.id IN ({','.join('?' * len(document_ids))})", tuple(document_ids)
    return conn.execute(
        f"""SELECT DISTINCT d.id AS document_id, d.issuer_id, d.issue_id, r.id AS reading_id
            FROM ipo_documents d
            JOIN ipo_downloads dl ON dl.document_id = d.id AND dl.status = 'ok'
            JOIN ipo_files f ON f.id = dl.file_id OR f.id IN (
                 SELECT z.file_id FROM ipo_zip_members z WHERE z.zip_file_id = dl.file_id AND z.outcome = 'stored')
            JOIN ipo_readings r ON r.file_id = f.id AND f.kind = 'pdf'
                 AND r.id = (SELECT max(r2.id) FROM ipo_readings r2 WHERE r2.file_id = f.id)
            WHERE r.outcome = 'text' {where}
              AND NOT EXISTS (SELECT 1 FROM ipo_extraction_runs x WHERE x.document_id = d.id
                              AND x.reading_id = r.id AND x.extractor = ? AND x.extractor_version = ?)
            ORDER BY d.id, r.id""", params + (EXTRACTOR, EXTRACTOR_VERSION)).fetchall()


def extract(conn: sqlite3.Connection, now: datetime, document_ids: list[int] | None = None) -> list[RunResult]:
    """Run the current rules over every pending (document, reading); one transaction per run."""
    results = []
    for row in pending(conn, document_ids):
        pages = [(p[0], p[1]) for p in conn.execute(
            "SELECT page_index, text FROM ipo_pages WHERE reading_id=? ORDER BY page_index", (row["reading_id"],))]
        found = find_details(pages)
        texts = dict(pages)
        at = utc_iso(now)
        unverified = 0
        try:
            conn.execute(
                """INSERT INTO ipo_extraction_runs (document_id, reading_id, extractor, extractor_version, ran_at,
                     pages_read, details_found) VALUES (?,?,?,?,?,?,?)""",
                (row["document_id"], row["reading_id"], EXTRACTOR, EXTRACTOR_VERSION, at,
                 sum(1 for i, _ in pages if i <= FRONT_PAGES), len(found)))
            for f in found:
                check = check_quote(f.quote, texts.get(f.page_index))
                status, detail = ("verified", None) if check.found else ("unverified", check.detail)
                unverified += status == "unverified"
                conn.execute(
                    """INSERT INTO ipo_facts (issuer_id, issue_id, document_id, reading_id, page_index, field, value,
                         unit, value_raw, quote, check_status, check_detail, extractor, extractor_version, rule,
                         extracted_at) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                    (row["issuer_id"], row["issue_id"], row["document_id"], row["reading_id"], f.page_index, f.field,
                     f.value, f.unit, f.value_raw, f.quote, status, detail, EXTRACTOR, EXTRACTOR_VERSION, f.rule, at))
            conn.commit()
        except BaseException:
            conn.rollback()
            raise
        results.append(RunResult(row["document_id"], row["reading_id"], len(pages), len(found), unverified))
    return results


def current_facts(conn: sqlite3.Connection, issue_id: int | None, at: datetime) -> list[sqlite3.Row]:
    """The facts as known at `at`: for each document file, those of the latest rules run at or
    before that time. `issue_id` None means every issue."""
    cutoff = utc_iso(at)
    issue_filter = "" if issue_id is None else "AND d.issue_id = ?"
    params = (cutoff,) + (() if issue_id is None else (issue_id,)) + (cutoff,)
    return conn.execute(
        f"""WITH runs AS (
              SELECT x.*, row_number() OVER (PARTITION BY x.document_id, r.file_id
                                             ORDER BY x.ran_at DESC, x.id DESC) AS n
              FROM ipo_extraction_runs x
              JOIN ipo_readings r ON r.id = x.reading_id
              JOIN ipo_documents d ON d.id = x.document_id
              WHERE x.ran_at <= ? {issue_filter})
            SELECT f.*, d.doc_type, p.page_label FROM runs
            JOIN ipo_facts f ON f.document_id = runs.document_id AND f.reading_id = runs.reading_id
                 AND f.extractor = runs.extractor AND f.extractor_version = runs.extractor_version
            JOIN ipo_documents d ON d.id = f.document_id
            LEFT JOIN ipo_pages p ON p.reading_id = f.reading_id AND p.page_index = f.page_index
            WHERE runs.n = 1 AND f.extracted_at <= ?
            ORDER BY f.issue_id, f.field, f.document_id, f.page_index, f.id""", params).fetchall()


@dataclass(frozen=True)
class Detail:
    """One field's state: the values found (only verified ones count) and whether they agree."""
    field: str
    facts: tuple                 # every current fact for this field, verified or not
    values: tuple[str, ...]      # the distinct verified values

    @property
    def agreed(self) -> str | None:
        """The value, when every verified fact agrees; None when there is none or they conflict."""
        return self.values[0] if len(self.values) == 1 else None

    @property
    def conflict(self) -> bool:
        return len(self.values) > 1


def details_by_field(facts: Iterable[sqlite3.Row]) -> dict[str, Detail]:
    grouped: dict[str, list] = {}
    for f in facts:
        grouped.setdefault(f["field"], []).append(f)
    return {field: Detail(field, tuple(rows), tuple(sorted({r["value"] for r in rows
                                                            if r["check_status"] == "verified"})))
            for field, rows in grouped.items()}
