"""The page-reference rule: a quote counts only if it is on the page it cites."""
from __future__ import annotations

from catalystiq.ipo.docs.quotes import MAX_QUOTE_CHARS, check_quote, normalize, pages_containing

PAGE = ("BID/OFFER PROGRAMME\nBID/OFFER OPENS ON: MONDAY,\n   DECEMBER 21, 2026\n"
        "PRICE BAND: ₹ 100 TO ₹ 110 PER EQUITY SHARE OF FACE VALUE OF ₹ 10 EACH")


def test_normalize_collapses_whitespace_and_remembers_where_each_character_came_from():
    n = normalize("  a\n\n b\tc  ")
    assert n.text == "a b c"
    assert [("  a\n\n b\tc  ")[i] for i in n.origin] == ["a", "\n", "b", "\t", "c"]


def test_a_quote_across_a_line_break_is_found_and_the_page_text_is_kept_verbatim():
    check = check_quote("OPENS ON: MONDAY, DECEMBER 21, 2026", PAGE)
    assert check.found and check.detail is None
    assert check.page_text_span == "OPENS ON: MONDAY,\n   DECEMBER 21, 2026"
    assert check.page_text_span in PAGE                  # what the database re-checks with instr()


def test_presentation_forms_match_their_plain_letters_but_the_stored_span_is_the_page_s():
    page = "The Ofﬁcer and the Board"            # 'ﬁ' ligature and a no-break space
    check = check_quote("Officer and the Board", page)
    assert check.found and check.page_text_span == "Ofﬁcer and the Board"


def test_matching_is_case_sensitive_and_otherwise_exact():
    assert not check_quote("price band", PAGE).found
    assert not check_quote("PRICE BAND: ₹ 100 TO ₹ 111", PAGE).found
    assert not check_quote("PRICEBAND", PAGE).found       # whitespace may differ, but not vanish


def test_reasons_are_given_when_a_quote_is_not_accepted():
    assert check_quote("OPENS", None).detail == "the cited page does not exist"
    assert check_quote(" \n ", PAGE).detail == "the quote is empty"
    assert check_quote("CLOSES ON", PAGE).detail == "the quote is not on the cited page"


def test_overlong_quotes_are_refused():
    page = "word " * 400
    assert check_quote(("word " * 150).strip(), page).found
    long = check_quote(("word " * 250).strip(), page)
    assert not long.found and str(MAX_QUOTE_CHARS) in long.detail


def test_pages_containing_finds_where_a_misplaced_quote_really_is():
    pages = {1: "cover", 2: "PRICE BAND:\n₹ 100", 3: "PRICE BAND: ₹ 100 again"}
    assert pages_containing("PRICE BAND: ₹ 100", pages) == [2, 3]
    assert pages_containing("", pages) == []
