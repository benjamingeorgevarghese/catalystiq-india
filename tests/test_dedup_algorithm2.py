"""Algorithm 2 (corporate_action_content_v2): pinned, feed-specific, conservatively normalised."""
import hashlib
import json

import pytest

from catalystiq.collectors.nse_announcements.identity import (
    ALGORITHM_2_FEEDS, NAMESPACE_V2, IdentityScopeError, algorithm2_for, corporate_action_content_key,
    normalise_whitespace, structure_problem)
from catalystiq.collectors.nse_announcements.models import DEDUP_ALGORITHM_VERSION, compute_dedup_key
from catalystiq.collectors.nse_announcements.parser import parse_feed
from tests.golden_vectors import GOLDEN
from tests.golden_vectors_v2 import GOLDEN_V2
from tests.identity_helpers import BUILDS, CA_LINK, build_bytes, ca_item, feed_doc


def items(build):
    return parse_feed(build_bytes(build), "Corporate_action").items


def key(a):
    return algorithm2_for(a.source_feed, a.title_raw, a.link, a.description, a.raw_item).key


def one(xml, feed="Corporate_action"):
    return parse_feed(feed_doc(xml), feed).items[0]


# ---------------------------------------------------------------- real observations
def test_fixtures_are_the_recorded_observations():
    for f in BUILDS.values():
        assert hashlib.sha256(build_bytes(f["file"].split("_")[0])).hexdigest() == f["sha256"]
    assert BUILDS["build3"]["sha256"] == "08c5cfefefae9ff320dcffd2d99bcc8f02880d0d790261a979378c8efd4bb5d1"


def test_reconstructed_builds_reproduce_the_stored_algorithm1_keys():
    """build1/build2 are reconstructions; they must give exactly the keys stored for rows 182-187 / 466-472."""
    for b in ("build1", "build2"):
        assert [a.dedup_key for a in items(b)] == BUILDS[b]["stored_dedup_keys_algorithm1"]


def test_each_build_shares_one_pubdate_that_changes_between_builds():
    stamps = {b: {a.published_at_raw for a in items(b)} for b in ("build1", "build2", "build3")}
    assert stamps == {"build1": {"23-Nov-2026 10:11:55"}, "build2": {"23-Nov-2026 12:11:55"},
                      "build3": {"23-Nov-2026 06:11:49"}}


def test_rebuilds_10_11_55_to_12_11_55_to_06_11_49_keep_one_identity():                         # test 1, 15
    by_company = {}
    for b in ("build1", "build2", "build3"):
        for a in items(b):
            by_company.setdefault(a.company_name_clean, set()).add(key(a))
    assert {c: ks for c, ks in by_company.items()} == {c: {k} for c, k in GOLDEN_V2.items()}
    # ... while algorithm 1 gives every rebuild a different identity (the original problem)
    a1 = {a.company_name_clean: set() for a in items("build3")}
    for b in ("build1", "build2", "build3"):
        for a in items(b):
            a1[a.company_name_clean].add(a.dedup_key)
    assert len(a1["Fusion CX Limited"]) == 3 and len(a1["S. P. Apparels Limited"]) == 2


def test_identical_repeat_gives_identical_key():                                                # test 2
    assert [key(a) for a in items("build3")] == [key(a) for a in items("build3")]


@pytest.mark.parametrize("company", sorted(GOLDEN_V2))
def test_golden_vectors_v2(company):
    [a] = [x for x in items("build3") if x.company_name_clean == company]
    assert key(a) == GOLDEN_V2[company]


def test_algorithm1_is_unchanged():                                                             # test 18
    assert DEDUP_ALGORITHM_VERSION == 1
    for title, raw_ts, link, desc, k in GOLDEN.values():
        assert compute_dedup_key(title, raw_ts, link, desc) == k


# ---------------------------------------------------------------- exact definition
def test_key_is_sha256_of_the_documented_json_payload():
    t, link, d = "Zee Ltd - Ex-Date: 25-Nov-2026", CA_LINK, "SERIES:EQ |PURPOSE:BUY BACK"
    payload = json.dumps([NAMESPACE_V2, t, link, d], ensure_ascii=False, separators=(",", ":"))
    assert corporate_action_content_key(t, link, d) == hashlib.sha256(payload.encode()).hexdigest()


def test_v2_keys_never_equal_v1_keys_for_the_same_item():
    for a in items("build3"):
        assert key(a) != a.dedup_key
        assert key(a) != compute_dedup_key(a.title_raw, "", a.link, a.description)


def test_missing_link_is_distinct_from_empty_or_present_link():
    assert len({corporate_action_content_key("T", None, "D"), corporate_action_content_key("T", "", "D"),
                corporate_action_content_key("T", "x", "D")}) == 3


# ---------------------------------------------------------------- conservative normalisation
BASE = dict(title="Vraj Iron and Steel Limited - Ex-Date: 25-Nov-2026", link=CA_LINK,
            desc="SERIES:EQ |PURPOSE:INTERIM DIVIDEND - RE 0.60 PER SHARE |FACE VALUE:10 |RECORD DATE:25-Nov-2026")


def k(**kw):
    v = {**BASE, **kw}
    return corporate_action_content_key(v["title"], v["link"], v["desc"])


def test_only_whitespace_runs_are_normalised():
    assert normalise_whitespace("  A \n\t B  ") == "A B"
    assert k(title=" Vraj Iron and  Steel Limited -\nEx-Date: 25-Nov-2026 \n") == k()
    assert k(desc=BASE["desc"].replace(" |", "  \n |")) == k()


@pytest.mark.parametrize("field, changed", [
    ("title", "VRAJ IRON AND STEEL LIMITED - Ex-Date: 25-Nov-2026"),               # case is NOT folded
    ("title", "Vraj Iron and Steel Ltd - Ex-Date: 25-Nov-2026"),                    # no abbreviation mapping
    ("title", "Vraj Iron and Steel Limited - Ex-Date: 25-NOV-2026"),                # date text kept verbatim
    ("title", "Vraj Iron and Steel Limited - Ex-Date: 26-Nov-2026"),                # different date
    ("title", "Vraj Iron and Steel Limited Ex-Date: 25-Nov-2026"),                  # punctuation kept
    ("desc", BASE["desc"].replace("0.60", "0.6")),                                  # amount text kept
    ("desc", BASE["desc"].replace("0.60", "0.75")),                                 # different amount
    ("desc", BASE["desc"].replace("INTERIM DIVIDEND", "FINAL DIVIDEND")),           # different purpose
    ("desc", BASE["desc"].replace("RECORD DATE:25-Nov-2026", "RECORD DATE:26-Nov-2026")),
    ("desc", BASE["desc"].replace("SERIES:EQ", "SERIES:BE")),
    ("desc", BASE["desc"].replace("FACE VALUE:10", "FACE VALUE:1")),
    ("desc", BASE["desc"][:-1]),                                                    # any character removed
    ("link", CA_LINK + "/"),                                                        # link kept exactly
    ("link", CA_LINK.upper()),
    ("link", None),
])
def test_anything_that_might_change_meaning_changes_the_key(field, changed):
    assert k(**{field: changed}) != k()


def test_attribute_order_and_duplicate_keys_split_rather_than_merge():                          # test 10, 11
    reordered = "SERIES:EQ |FACE VALUE:10 |PURPOSE:INTERIM DIVIDEND - RE 0.60 PER SHARE |RECORD DATE:25-Nov-2026"
    duplicated = BASE["desc"] + " |PURPOSE:INTERIM DIVIDEND - RE 0.60 PER SHARE"
    assert len({k(), k(desc=reordered), k(desc=duplicated)}) == 3
    a = one(ca_item("Vraj", "X", extra="").replace("PURPOSE:X", "PURPOSE:X |PURPOSE:Y"))
    assert [p for p in a.attributes if p[0] == "PURPOSE"] == [("PURPOSE", "X"), ("PURPOSE", "Y")]   # kept losslessly


# ---------------------------------------------------------------- scope and eligibility
def test_algorithm2_refuses_every_other_feed():
    assert ALGORITHM_2_FEEDS == frozenset({"Corporate_action"})
    a = items("build3")[0]
    for feed in ("Online_announcements", "Board_Meetings", "Financial_Results", "corporate_action", ""):
        with pytest.raises(IdentityScopeError):
            algorithm2_for(feed, a.title_raw, a.link, a.description, a.raw_item)


@pytest.mark.parametrize("item, reason", [
    (ca_item("Zee", "BUY BACK", extra="<guid>123</guid>"), "unexpected element <guid>"),
    (ca_item("Zee", "BUY BACK").replace("<item>", '<item id="1">'), "<item> has attributes"),
    (ca_item("Zee", "BUY BACK").replace("<link>", '<link rel="x">'), "<link> has attributes"),
    (ca_item("Zee", "BUY BACK", extra="<title>dup</title>"), "appears more than once"),
    (ca_item("Zee", "BUY BACK", title=""), "title missing"),
    (ca_item("Zee", "BUY BACK", description=""), "description missing"),
])
def test_unexpected_structure_or_missing_fields_are_not_eligible(item, reason):
    a = one(item)
    d = algorithm2_for("Corporate_action", a.title_raw, a.link, a.description, a.raw_item)
    assert d.key is None and reason in d.reason


def test_real_items_are_eligible():
    assert all(structure_problem(a.raw_item) is None for b in ("build1", "build2", "build3") for a in items(b))
