"""Collector + repository identity behaviour on fresh (in-memory) databases."""
import sqlite3
from datetime import timedelta

import pytest

from catalystiq.collectors.nse_announcements.parser import parse_feed
from catalystiq.database import AnnouncementRepository, create_database
from tests.identity_helpers import build_bytes, build_time, ca_item, collect, feed_doc, q

T = build_time("build1")


@pytest.fixture
def repo():
    return AnnouncementRepository(create_database(":memory:"))


def ann(repo):
    return [dict(r) for r in repo.conn.execute("SELECT * FROM announcements ORDER BY id")]


def variants(repo, ann_id=None):
    sql = "SELECT * FROM announcement_variants" + (" WHERE announcement_id=?" if ann_id else "") + " ORDER BY id"
    return [dict(r) for r in repo.conn.execute(sql, (ann_id,) if ann_id else ())]


def flags(repo, flag):
    return [dict(r) for r in repo.conn.execute("SELECT * FROM announcement_quality_flags WHERE flag=?", (flag,))]


# ---------------------------------------------------------------- the real three-build replay
def test_replaying_the_three_real_builds_stores_seven_announcements(repo):                    # test 1, 15
    r1, r2, r3 = (collect(repo, b, build_time(b)) for b in ("build1", "build2", "build3"))
    assert (r1.items_new, r2.items_new, r3.items_new) == (6, 1, 0)                  # only S. P. Apparels is new
    assert (r1.items_new_variants, r2.items_new_variants, r3.items_new_variants) == (6, 7, 7)
    rows = ann(repo)
    assert len(rows) == 7 and {r["dedup_version"] for r in rows} == {2}
    assert sorted(r["company_name_clean"] for r in rows) == sorted(
        a.company_name_clean for a in parse_feed(build_bytes("build3"), "Corporate_action").items)
    # every observed pubDate is preserved on the owning announcement
    fusion = next(r for r in rows if r["company_name_clean"] == "Fusion CX Limited")
    assert [v["published_at_raw"] for v in variants(repo, fusion["id"])] == [
        "23-Nov-2026 10:11:55", "23-Nov-2026 12:11:55", "23-Nov-2026 06:11:49"]
    assert fusion["published_at_raw"] == "23-Nov-2026 10:11:55"                     # first form kept on the row
    sp = next(r for r in rows if r["company_name_clean"] == "S. P. Apparels Limited")
    assert [v["published_at_raw"] for v in variants(repo, sp["id"])] == ["23-Nov-2026 12:11:55", "23-Nov-2026 06:11:49"]
    assert len(variants(repo)) == 20
    assert {v["pubdate_semantics"] for v in variants(repo)} == {"feed_generation"}
    keys = q(repo.conn, "SELECT namespace, count(*) FROM announcement_identity_keys GROUP BY 1 ORDER BY 1")
    assert [tuple(k) for k in keys] == [("corporate_action_content_v2", 7), ("nse_item_v1", 20)]


def test_collecting_the_same_build_again_adds_nothing(repo):                                  # test 2
    collect(repo, "build3", build_time("build3"))
    again = collect(repo, "build3", build_time("build3") + timedelta(minutes=5))
    assert (again.items_new, again.items_new_variants) == (0, 0)
    assert len(ann(repo)) == 7 and len(variants(repo)) == 7
    v = variants(repo)[0]
    assert v["first_seen_at"] < v["last_seen_at"] and v["first_seen_fetch_id"] != v["last_seen_fetch_id"]


def test_provenance_tracks_fetches_per_feed_and_per_form(repo):                               # test 20
    ids = [collect(repo, b, build_time(b)) and repo.conn.execute("SELECT max(id) FROM fetch_log").fetchone()[0]
           for b in ("build1", "build2", "build3")]
    fusion = next(r for r in ann(repo) if r["company_name_clean"] == "Fusion CX Limited")
    [src] = q(repo.conn, "SELECT * FROM announcement_sources WHERE announcement_id=?", fusion["id"])
    assert (src["feed_name"], src["first_seen_fetch_id"], src["last_seen_fetch_id"]) == ("Corporate_action", ids[0], ids[2])
    assert fusion["first_seen_fetch_id"] == ids[0] and fusion["last_seen_at"] == src["last_seen_at"]
    assert [(v["first_seen_fetch_id"], v["last_seen_fetch_id"]) for v in variants(repo, fusion["id"])] == [
        (ids[0], ids[0]), (ids[1], ids[1]), (ids[2], ids[2])]
    log = q(repo.conn, "SELECT items_new, items_new_variants FROM fetch_log ORDER BY id")
    assert [tuple(r) for r in log] == [(6, 6), (1, 7), (0, 7)]


# ---------------------------------------------------------------- cross-feed
def test_byte_identical_item_in_two_feeds_is_one_announcement(repo):                          # test 3
    item = ca_item("Zee Entertainment Enterprises Limited", "BUY BACK")
    collect(repo, feed_doc(item), T)
    r = collect(repo, feed_doc(item), T + timedelta(minutes=1), feed="Other_feed")
    assert r.items_new == 0 and len(ann(repo)) == 1
    assert [s["feed_name"] for s in q(repo.conn, "SELECT feed_name FROM announcement_sources ORDER BY 1")] == [
        "Corporate_action", "Other_feed"]
    assert [(v["feed_name"], v["pubdate_semantics"]) for v in variants(repo)] == [
        ("Corporate_action", "feed_generation"), ("Other_feed", "unknown")]


def test_feed_specific_rule_never_merges_an_algorithm1_feed_sighting(repo):
    """Same content with a different pubDate in another feed is a separate record (no global rule)."""
    collect(repo, feed_doc(ca_item("Zee Entertainment Enterprises Limited", "BUY BACK")), T)
    r = collect(repo, feed_doc(ca_item("Zee Entertainment Enterprises Limited", "BUY BACK", pub="23-Nov-2026 12:11:55")),
                T + timedelta(hours=1), feed="Other_feed")
    assert r.items_new == 1 and len(ann(repo)) == 2
    other = ann(repo)[1]
    assert other["dedup_version"] == 1 and other["source_feed"] == "Other_feed"
    assert q(repo.conn, "SELECT count(*) FROM announcement_identity_keys WHERE namespace="
                        "'corporate_action_content_v2' AND announcement_id=?", other["id"])[0][0] == 0


def test_online_announcements_stays_on_algorithm1_and_only_flags_a_repeat(repo):
    nav = ("<item><title>UTI Fund</title><link>https://x/a.pdf</link><description>NAV is Rs. 1 |SUBJECT: "
           "Declaration of NAV</description><pubDate>{}</pubDate></item>")
    collect(repo, feed_doc(nav.format("23-Nov-2026 10:47:00")), T, feed="Online_announcements")
    r = collect(repo, feed_doc(nav.format("23-Nov-2026 11:47:00")), T + timedelta(hours=1), feed="Online_announcements")
    assert r.items_new == 1 and len(ann(repo)) == 2 and {a["dedup_version"] for a in ann(repo)} == {1}
    [f] = flags(repo, "content_repeat_new_pubdate")
    assert f["announcement_id"] == ann(repo)[1]["id"] and '"prior_announcement_id": %d' % ann(repo)[0]["id"] in f["detail_json"]
    assert repo.policy_for("Online_announcements").dedup_algorithm == 1


# ---------------------------------------------------------------- false-merge protection (record level)
FALSE_MERGE_PAIRS = {
    "two different dividends, same company": (                                                  # test 4
        ca_item("Fusion CX Limited", "INTERIM DIVIDEND - RE 0.75 PER SHARE", "27-Nov-2026"),
        ca_item("Fusion CX Limited", "SPECIAL DIVIDEND - RE 2 PER SHARE", "27-Nov-2026")),
    "same company, different ex-dates": (                                                       # test 5
        ca_item("Fusion CX Limited", "DIVIDEND - RE 0.75 PER SHARE", "27-Nov-2026"),
        ca_item("Fusion CX Limited", "DIVIDEND - RE 0.75 PER SHARE", "04-Dec-2026")),
    "same company, different amounts": (                                                        # test 6
        ca_item("Fusion CX Limited", "DIVIDEND - RE 0.75 PER SHARE"),
        ca_item("Fusion CX Limited", "DIVIDEND - RE 0.80 PER SHARE")),
    "bonus and dividend, same company": (                                                       # test 7
        ca_item("Fusion CX Limited", "BONUS 1:1"),
        ca_item("Fusion CX Limited", "DIVIDEND - RE 0.75 PER SHARE")),
    "missing ex-date vs present": (                                                             # test 8
        ca_item("Fusion CX Limited", "DIVIDEND - RE 0.75 PER SHARE", title="Fusion CX Limited"),
        ca_item("Fusion CX Limited", "DIVIDEND - RE 0.75 PER SHARE")),
    "missing amount vs present": (                                                              # test 9
        ca_item("Fusion CX Limited", "DIVIDEND"),
        ca_item("Fusion CX Limited", "DIVIDEND - RE 0.75 PER SHARE")),
    "attribute order differs": (                                                                # test 10
        ca_item("Fusion CX Limited", "BUY BACK", description="SERIES:EQ |PURPOSE:BUY BACK |FACE VALUE:1"),
        ca_item("Fusion CX Limited", "BUY BACK", description="SERIES:EQ |FACE VALUE:1 |PURPOSE:BUY BACK")),
    "duplicate attribute key": (                                                                # test 11
        ca_item("Fusion CX Limited", "BUY BACK", description="SERIES:EQ |PURPOSE:BUY BACK"),
        ca_item("Fusion CX Limited", "BUY BACK", description="SERIES:EQ |PURPOSE:BUY BACK |PURPOSE:BUY BACK")),
    "amended amount": (                                                                         # test 12 (record level)
        ca_item("Vraj Iron and Steel Limited", "INTERIM DIVIDEND - RE 0.60 PER SHARE"),
        ca_item("Vraj Iron and Steel Limited", "INTERIM DIVIDEND - RE 0.65 PER SHARE")),
    "identical purpose, different companies (Interarch vs S. P. Apparels)": (                  # test 13
        ca_item("Interarch Building Solutions Limited",
                "FACE VALUE SPLIT (SUB-DIVISION) - FROM RS 10/- PER SHARE TO RS 2/- PER SHARE", "30-Nov-2026", face="10"),
        ca_item("S. P. Apparels Limited",
                "FACE VALUE SPLIT (SUB-DIVISION) - FROM RS 10/- PER SHARE TO RS 2/- PER SHARE", "10-Dec-2026", face="10")),
    "company name case differs": (
        ca_item("VARVEE GLOBAL LIMITED", "BUY BACK"), ca_item("Varvee Global Limited", "BUY BACK")),
}


@pytest.mark.parametrize("name", sorted(FALSE_MERGE_PAIRS))
def test_different_corporate_actions_are_never_merged(repo, name):                            # test 17 (record level)
    first, second = FALSE_MERGE_PAIRS[name]
    collect(repo, feed_doc(first), T)
    r = collect(repo, feed_doc(second.replace("10:11:55", "12:11:55")), T + timedelta(hours=2))
    assert r.items_new == 1 and len(ann(repo)) == 2
    assert {a["dedup_version"] for a in ann(repo)} == {2}


def test_whitespace_only_rebuild_is_the_same_record_with_a_new_variant(repo):
    collect(repo, feed_doc(ca_item("Zee Entertainment Enterprises Limited", "BUY BACK")), T)
    spaced = ca_item("Zee  Entertainment Enterprises Limited", "BUY BACK", pub="23-Nov-2026 12:11:55")
    r = collect(repo, feed_doc(spaced), T + timedelta(hours=2))
    assert (r.items_new, r.items_new_variants) == (0, 1) and len(variants(repo)) == 2


# ---------------------------------------------------------------- eligibility fallback
def test_unexpected_structure_falls_back_to_algorithm1_and_is_flagged(repo):
    odd = ca_item("Zee Entertainment Enterprises Limited", "BUY BACK", extra="<guid>A1</guid>")
    collect(repo, feed_doc(odd), T)
    r = collect(repo, feed_doc(odd.replace("10:11:55", "12:11:55")), T + timedelta(hours=2))
    rows = ann(repo)
    assert r.items_new == 1 and len(rows) == 2 and {a["dedup_version"] for a in rows} == {1}   # separate, not guessed
    assert len(flags(repo, "identity_algorithm2_ineligible")) == 2
    assert len(flags(repo, "content_repeat_new_pubdate")) == 1                     # ... and the repeat is visible


# ---------------------------------------------------------------- schema-level guarantees
def test_schema_refuses_algorithm2_for_any_other_feed(repo):
    with pytest.raises(sqlite3.IntegrityError, match="CHECK"):
        repo.conn.execute("INSERT INTO feed_policies (feed_name, dedup_algorithm, identity_namespace, pubdate_semantics,"
                          " semantics_basis, evidence, decided_by, effective_from) VALUES ('Online_announcements', 2,"
                          " 'corporate_action_content_v2', 'unknown', 'assumed', 'x', 'x', 'now')")


def test_v2_key_cannot_point_at_a_non_corporate_action_announcement(repo):
    collect(repo, feed_doc(ca_item("Zee", "BUY BACK")), T, feed="Online_announcements")
    with pytest.raises(sqlite3.IntegrityError, match="Corporate_action-only"):
        repo.conn.execute("INSERT INTO announcement_identity_keys VALUES ('corporate_action_content_v2', ?, 1, 'n', 't', NULL)",
                          ("a" * 64,))


def test_identity_keys_variants_and_policies_are_append_only(repo):
    collect(repo, "build3", build_time("build3"))
    for sql in ("UPDATE announcement_identity_keys SET announcement_id=2 WHERE announcement_id=1",
                "DELETE FROM announcement_identity_keys",
                "UPDATE announcement_variants SET published_at_raw='x'",
                "UPDATE announcement_variants SET raw_item='x'",
                "DELETE FROM announcement_variants",
                "UPDATE feed_policies SET evidence='rewritten'",
                "UPDATE feed_policies SET dedup_algorithm=1, identity_namespace='nse_item_v1'",
                "DELETE FROM feed_policies"):
        with pytest.raises(sqlite3.DatabaseError):
            repo.conn.execute(sql)
    repo.conn.execute("UPDATE feed_policies SET superseded_at='2026-12-01T00:00:00+00:00'")   # closing is allowed
    with pytest.raises(sqlite3.DatabaseError):
        repo.conn.execute("UPDATE feed_policies SET superseded_at=NULL")                       # ... once


def test_without_a_current_policy_corporate_action_reverts_to_algorithm1(repo):
    repo.conn.execute("UPDATE feed_policies SET superseded_at='2026-12-01T00:00:00+00:00'")
    p = repo.policy_for("Corporate_action")
    assert (p.dedup_algorithm, p.namespace, p.pubdate_semantics, p.policy_id) == (1, "nse_item_v1", "unknown", None)
