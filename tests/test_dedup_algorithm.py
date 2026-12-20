"""Dedup identity is versioned and pinned; derived fields can never alter it."""
from dataclasses import replace

import pytest

from catalystiq.collectors.nse_announcements.models import (
    DEDUP_ALGORITHM_VERSION, Announcement, compute_dedup_key)
from catalystiq.collectors.nse_announcements.parser import parse_feed
from tests.golden_vectors import GOLDEN


def test_algorithm_version_is_one():
    assert DEDUP_ALGORITHM_VERSION == 1


@pytest.mark.parametrize("name", sorted(GOLDEN))
def test_golden_vectors_from_real_stored_rows(name):
    title, raw_ts, link, desc, key = GOLDEN[name]
    assert compute_dedup_key(title, raw_ts, link, desc) == key


def test_golden_vectors_also_reproduce_via_the_parser_and_dataclass():
    title, raw_ts, link, desc, key = GOLDEN["results_with_link"]
    xml = (f"<rss><channel><item><title>{title}</title><link>{link}</link><description>{desc}</description>"
           f"<pubDate>{raw_ts}</pubDate></item></channel></rss>")
    a = parse_feed(xml, "Whatever_Feed").items[0]            # feed name is NOT part of the key
    assert a.dedup_key == key


def test_derived_fields_never_influence_the_key():
    a = parse_feed("<rss><channel><item><title>Zee Ltd - Ex-Date: 25-Nov-2026</title>"
                   "<description>SERIES:EQ |PURPOSE:DIV</description><pubDate>23-Nov-2026 10:11:55</pubDate>"
                   "</item></channel></rss>", "Corporate_action").items[0]
    assert a.company_name_clean == "Zee Ltd" and a.title_raw.endswith("25-Nov-2026")
    changed = replace(a, company_name_clean="Completely Different", category="Other", attributes=(("X", "Y"),),
                      published_at=None, published_precision=None, published_format="none",
                      feed_symbol="ZEEL", source_feed="Another")
    assert changed.dedup_key == a.dedup_key == compute_dedup_key(a.title_raw, a.published_at_raw, a.link, a.description)


def test_key_depends_on_raw_title_not_cleaned_title():
    a = Announcement(title_raw="Zee Ltd - Ex-Date: 25-Nov-2026", description="d", link=None, published_at=None,
                     published_at_raw="x", source_feed="f", company_name_clean="Zee Ltd")
    b = replace(a, title_raw="Zee Ltd")                    # cleaned form must NOT collide with the raw one
    assert a.dedup_key != b.dedup_key


def test_whitespace_and_case_normalisation_is_part_of_algorithm_1():
    assert compute_dedup_key("  A   B ", " 1 ", None, "d  d") == compute_dedup_key("a b", "1", "", "d d")
