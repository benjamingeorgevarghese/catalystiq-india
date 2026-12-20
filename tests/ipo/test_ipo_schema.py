"""The IPO schema protects its own evidence: immutability, formats and consistency are enforced by SQLite."""
from __future__ import annotations

import sqlite3

import pytest

from catalystiq.ipo.db.migrations import i0001_watcher

TS = "2026-12-15T18:01:00.000000+00:00"
LATER = "2026-12-15T18:30:00.000000+00:00"
EARLIER = "2026-12-15T17:00:00.000000+00:00"
KEY = "a" * 64
LINK = "https://nsearchives.nseindia.com/corporate/FP_INE1EEP01028_15DEC2026.pdf"


def _fetch(db, status="running", **cols):
    values = {"feed": "Offer_Documents", "url": "https://nsearchives.nseindia.com/content/RSS/Offer_Documents.xml",
              "watcher_version": 1, "started_at": TS, "status": status, **cols}
    cur = db.execute(f"INSERT INTO ipo_fetch_log ({','.join(values)}) VALUES ({','.join('?' * len(values))})",
                     tuple(values.values()))
    return cur.lastrowid


def _item(db, key=KEY, fetch_id=None):
    return db.execute("INSERT INTO ipo_feed_items (feed, item_key, item_key_version, raw_item, first_seen_at, "
                      "first_seen_fetch_id) VALUES ('Offer_Documents', ?, 1, '<item/>', ?, ?)",
                      (key, TS, fetch_id)).lastrowid


def _classification(db, item_id, relevance="ipo_document", **cols):
    values = {"item_id": item_id, "classifier_version": 1, "classified_at": TS, "relevance": relevance,
              "board": "unknown", "reasons_json": "[]"}
    if relevance == "ipo_document":
        values.update(doc_type="prospectus", company_name="Lalbaba Engineering Limited",
                      name_key="LALBABA ENGINEERING LTD")
    values.update(cols)
    cur = db.execute(f"INSERT INTO ipo_item_classifications ({','.join(values)}) "
                     f"VALUES ({','.join('?' * len(values))})", tuple(values.values()))
    return cur.lastrowid


def _issuer(db, item_id, name="LALBABA ENGINEERING LTD", isin=None):
    return db.execute("INSERT INTO ipo_issuers (name_key, loose_key, display_name, isin, first_seen_at, "
                      "first_seen_item_id) VALUES (?, ?, ?, ?, ?, ?)",
                      (name, name.replace(" ", ""), name.title(), isin, TS, item_id)).lastrowid


def _issue(db, issuer_id, item_id):
    return db.execute("INSERT INTO ipo_issues (issuer_id, first_evidence_item_id, created_at) VALUES (?,?,?)",
                      (issuer_id, item_id, TS)).lastrowid


@pytest.fixture
def base(ipo_db):
    """One item with a classification, an issuer and an issue."""
    item = _item(ipo_db)
    cls = _classification(ipo_db, item)
    issuer = _issuer(ipo_db, item)
    issue = _issue(ipo_db, issuer, item)
    return {"db": ipo_db, "item": item, "cls": cls, "issuer": issuer, "issue": issue}


def _snapshot(db, issue_id, *, row_count=1, captured_at=TS, supersedes=None):
    return db.execute(
        "INSERT INTO ipo_subscription_snapshots (issue_id, source_kind, source_ref, as_of, as_of_raw, captured_at, "
        "is_final, row_count, supersedes_snapshot_id) VALUES (?, 'owner_capture', 'NSE IPO page', ?, "
        "'2026-12-15 17:00', ?, 0, ?, ?)", (issue_id, EARLIER, captured_at, row_count, supersedes)).lastrowid


def test_schema_shape(ipo_db):
    tables = {r[0] for r in ipo_db.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    assert i0001_watcher.EXPECTED_TABLES | {"schema_migrations"} <= tables       # i0002 adds its own (its tests)
    triggers = ipo_db.execute("SELECT count(*) FROM sqlite_master WHERE type='trigger'").fetchone()[0]
    assert len(i0001_watcher.TRIGGERS) == 26 and triggers >= 26
    # database_fingerprint (used to prove a failed migration changed nothing) needs rowid tables
    sql = " ".join(r[0] for r in ipo_db.execute("SELECT sql FROM sqlite_master WHERE type='table'"))
    assert "WITHOUT ROWID" not in sql.upper()
    # every table and index is IPO-prefixed, so nothing can be mistaken for a main-database object
    names = [r[0] for r in ipo_db.execute("SELECT name FROM sqlite_master WHERE type IN ('table','index','trigger') "
                                          "AND name NOT LIKE 'sqlite_%' AND name <> 'schema_migrations'")]
    assert names and all(n.startswith(("ipo_", "idx_ipo_")) for n in names)


@pytest.mark.parametrize("bad", ["2026-12-15 18:01:00", "2026-12-15T18:01:00+00:00",
                                 "2026-12-15T23:31:00.000000+05:30", "yesterday"])
def test_timestamps_must_be_utc_with_microseconds(ipo_db, bad):
    with pytest.raises(sqlite3.IntegrityError, match="CHECK"):
        _fetch(ipo_db, started_at=bad)


def test_feed_items_are_immutable_evidence(base):
    db = base["db"]
    with pytest.raises(sqlite3.IntegrityError, match="source evidence is immutable"):
        db.execute("UPDATE ipo_feed_items SET title_raw='x'")
    with pytest.raises(sqlite3.IntegrityError, match="rows may not be deleted"):
        db.execute("DELETE FROM ipo_feed_items")
    with pytest.raises(sqlite3.IntegrityError, match="UNIQUE"):
        _item(db)                                            # same (feed, item_key)
    with pytest.raises(sqlite3.IntegrityError, match="CHECK"):
        _item(db, key="short")


def test_sightings_are_immutable(base):
    db = base["db"]
    fetch = _fetch(db)
    db.execute("INSERT INTO ipo_item_sightings VALUES (?, 0, ?)", (fetch, base["item"]))
    with pytest.raises(sqlite3.IntegrityError, match="sightings are immutable"):
        db.execute("UPDATE ipo_item_sightings SET position=1")
    with pytest.raises(sqlite3.IntegrityError, match="rows may not be deleted"):
        db.execute("DELETE FROM ipo_item_sightings")


def test_fetch_row_finishes_once_then_freezes(ipo_db):
    fetch = _fetch(ipo_db)
    with pytest.raises(sqlite3.IntegrityError, match="identity fields are immutable"):
        ipo_db.execute("UPDATE ipo_fetch_log SET feed='Circulars' WHERE id=?", (fetch,))
    ipo_db.execute("UPDATE ipo_fetch_log SET status='ok', finished_at=? WHERE id=?", (LATER, fetch))
    with pytest.raises(sqlite3.IntegrityError, match="a finished fetch cannot be modified"):
        ipo_db.execute("UPDATE ipo_fetch_log SET items_seen=5 WHERE id=?", (fetch,))
    with pytest.raises(sqlite3.IntegrityError, match="rows may not be deleted"):
        ipo_db.execute("DELETE FROM ipo_fetch_log")


def test_fetch_status_consistency(ipo_db):
    with pytest.raises(sqlite3.IntegrityError, match="CHECK"):
        _fetch(ipo_db, status="ok")                                  # finished status needs finished_at
    with pytest.raises(sqlite3.IntegrityError, match="CHECK"):
        _fetch(ipo_db, status="running", finished_at=LATER)
    with pytest.raises(sqlite3.IntegrityError, match="CHECK"):
        _fetch(ipo_db, status="error", finished_at=LATER)            # an error needs its kind
    with pytest.raises(sqlite3.IntegrityError, match="CHECK"):
        _fetch(ipo_db, status="ok", finished_at=LATER, error_kind="network")
    _fetch(ipo_db, status="error", finished_at=LATER, error_kind="network", error="timeout")


def test_classifications_are_append_only_and_consistent(base):
    db = base["db"]
    with pytest.raises(sqlite3.IntegrityError, match="classifications are append-only"):
        db.execute("UPDATE ipo_item_classifications SET relevance='not_ipo'")
    with pytest.raises(sqlite3.IntegrityError, match="rows may not be deleted"):
        db.execute("DELETE FROM ipo_item_classifications")
    with pytest.raises(sqlite3.IntegrityError, match="UNIQUE"):
        _classification(db, base["item"])                            # same classifier version twice
    _classification(db, base["item"], classifier_version=2)          # a new version adds a row
    other = _item(db, key="b" * 64)
    with pytest.raises(sqlite3.IntegrityError, match="CHECK"):
        _classification(db, other, relevance="ipo_document", doc_type=None)
    with pytest.raises(sqlite3.IntegrityError, match="CHECK"):
        _classification(db, other, relevance="not_ipo", doc_type="prospectus")
    with pytest.raises(sqlite3.IntegrityError, match="CHECK"):
        _classification(db, other, relevance="ipo_circular", circular_kind="listing")   # no company
    with pytest.raises(sqlite3.IntegrityError, match="CHECK"):
        _classification(db, other, relevance="malformed", reasons_json="not json")
    with pytest.raises(sqlite3.IntegrityError, match="CHECK"):
        _classification(db, other, isin="INE1EEP0102X")


def test_issuer_isin_can_be_set_once_and_never_changed(base):
    db = base["db"]
    db.execute("UPDATE ipo_issuers SET isin='INE1EEP01028' WHERE id=?", (base["issuer"],))
    with pytest.raises(sqlite3.IntegrityError, match="an ISIN may only be set once"):
        db.execute("UPDATE ipo_issuers SET isin='INE448U01011' WHERE id=?", (base["issuer"],))
    with pytest.raises(sqlite3.IntegrityError, match="an ISIN may only be set once"):
        db.execute("UPDATE ipo_issuers SET isin=NULL WHERE id=?", (base["issuer"],))
    with pytest.raises(sqlite3.IntegrityError, match="identity is immutable"):
        db.execute("UPDATE ipo_issuers SET display_name='Other' WHERE id=?", (base["issuer"],))
    with pytest.raises(sqlite3.IntegrityError, match="rows may not be deleted"):
        db.execute("DELETE FROM ipo_issuers")
    item2 = _item(db, key="b" * 64)
    with pytest.raises(sqlite3.IntegrityError, match="UNIQUE"):
        _issuer(db, item2, name="SOMEONE ELSE LTD", isin="INE1EEP01028")     # one ISIN, one issuer


def test_issues_are_immutable(base):
    with pytest.raises(sqlite3.IntegrityError, match="issues are immutable"):
        base["db"].execute("UPDATE ipo_issues SET created_at=?", (LATER,))
    with pytest.raises(sqlite3.IntegrityError, match="rows may not be deleted"):
        base["db"].execute("DELETE FROM ipo_issues")


def _event(db, base, event_type="prospectus_filed", issue_id="default", link=LINK, item=None, issuer=None):
    issue_id = base["issue"] if issue_id == "default" else issue_id
    return db.execute(
        "INSERT INTO ipo_events (issuer_id, issue_id, event_type, event_date, link, source_item_id, "
        "classification_id, detected_at) VALUES (?,?,?,?,?,?,?,?)",
        (issuer or base["issuer"], issue_id, event_type, "2026-12-15", link, item or base["item"], base["cls"], TS))


def test_events_rules(base):
    db = base["db"]
    with pytest.raises(sqlite3.IntegrityError, match="CHECK"):
        _event(db, base, "draft_filed")                              # drafts belong to no issue
    with pytest.raises(sqlite3.IntegrityError, match="CHECK"):
        _event(db, base, "prospectus_filed", issue_id=None)          # everything else needs an issue
    item2 = _item(db, key="b" * 64)
    other_issuer = _issuer(db, item2, name="SOMEONE ELSE LTD")
    with pytest.raises(sqlite3.IntegrityError, match="the issue belongs to a different issuer"):
        _event(db, base, issuer=other_issuer)
    _event(db, base)
    with pytest.raises(sqlite3.IntegrityError, match="UNIQUE"):
        _event(db, base, item=item2)                                 # same document, same event type
    with pytest.raises(sqlite3.IntegrityError, match="events are immutable"):
        db.execute("UPDATE ipo_events SET event_date='2026-12-16'")
    with pytest.raises(sqlite3.IntegrityError, match="rows may not be deleted"):
        db.execute("DELETE FROM ipo_events")


def test_documents_must_be_on_nse_archives(base):
    db = base["db"]

    def doc(url):
        db.execute("INSERT INTO ipo_documents (url, doc_type, issuer_id, issue_id, source_item_id, registered_at) "
                   "VALUES (?, 'prospectus', ?, ?, ?, ?)", (url, base["issuer"], base["issue"], base["item"], TS))

    for bad in ["http://nsearchives.nseindia.com/corporate/x.pdf", "https://www.nseindia.com/api/x",
                "https://evil.example/nsearchives.nseindia.com/x.pdf"]:
        with pytest.raises(sqlite3.IntegrityError, match="CHECK"):
            doc(bad)
    doc(LINK)
    with pytest.raises(sqlite3.IntegrityError, match="the document registry is immutable"):
        db.execute("UPDATE ipo_documents SET doc_type='advertisement'")


def test_snapshot_rows_seal_at_the_declared_count(base):
    db = base["db"]
    snap = _snapshot(db, base["issue"], row_count=2)
    db.execute("INSERT INTO ipo_subscription_rows (snapshot_id, category, times_subscribed) VALUES (?, 'QIB', 75.5)",
               (snap,))
    db.execute("INSERT INTO ipo_subscription_rows (snapshot_id, category, times_subscribed) VALUES (?, 'TOTAL', 30)",
               (snap,))
    with pytest.raises(sqlite3.IntegrityError, match="this snapshot is sealed"):
        db.execute("INSERT INTO ipo_subscription_rows (snapshot_id, category, times_subscribed) "
                   "VALUES (?, 'RETAIL', 9)", (snap,))
    with pytest.raises(sqlite3.IntegrityError, match="snapshot rows are immutable"):
        db.execute("UPDATE ipo_subscription_rows SET times_subscribed=1")
    with pytest.raises(sqlite3.IntegrityError, match="snapshots are immutable"):
        db.execute("UPDATE ipo_subscription_snapshots SET is_final=1")
    with pytest.raises(sqlite3.IntegrityError, match="rows may not be deleted"):
        db.execute("DELETE FROM ipo_subscription_snapshots")


def test_snapshot_row_values_are_checked(base):
    db = base["db"]
    snap = _snapshot(db, base["issue"], row_count=3)
    for cols, vals in [("category, times_subscribed", "'BOGUS', 1"), ("category", "'QIB'"),
                       ("category, shares_offered, shares_bid", "'QIB', 0, 5"),
                       ("category, times_subscribed", "'QIB', -1")]:
        with pytest.raises(sqlite3.IntegrityError, match="CHECK"):
            db.execute(f"INSERT INTO ipo_subscription_rows (snapshot_id, {cols}) VALUES ({snap}, {vals})")


def test_corrections_chain_same_issue_and_later(base):
    db = base["db"]
    first = _snapshot(db, base["issue"])
    with pytest.raises(sqlite3.IntegrityError, match="captured later"):
        _snapshot(db, base["issue"], captured_at=EARLIER, supersedes=first)
    item2 = _item(db, key="b" * 64)
    other_issue = _issue(db, base["issuer"], item2)
    with pytest.raises(sqlite3.IntegrityError, match="same issue"):
        _snapshot(db, other_issue, captured_at=LATER, supersedes=first)
    second = _snapshot(db, base["issue"], captured_at=LATER, supersedes=first)
    with pytest.raises(sqlite3.IntegrityError, match="UNIQUE"):
        _snapshot(db, base["issue"], captured_at=LATER, supersedes=first)      # corrected only once
    _snapshot(db, base["issue"], captured_at=LATER, supersedes=second)         # the chain continues


def test_quality_flags_are_append_only(base):
    db = base["db"]
    with pytest.raises(sqlite3.IntegrityError, match="CHECK"):
        db.execute("INSERT INTO ipo_quality_flags (flag, severity, detail_json, detector_version, flagged_at) "
                   "VALUES ('malformed_item', 'warning', '{}', 1, ?)", (TS,))            # must point at something
    with pytest.raises(sqlite3.IntegrityError, match="CHECK"):
        db.execute("INSERT INTO ipo_quality_flags (flag, severity, item_id, detail_json, detector_version, "
                   "flagged_at) VALUES ('made_up_flag', 'warning', ?, '{}', 1, ?)", (base["item"], TS))
    db.execute("INSERT INTO ipo_quality_flags (flag, severity, item_id, detail_json, detector_version, flagged_at) "
               "VALUES ('malformed_item', 'warning', ?, '{}', 1, ?)", (base["item"], TS))
    with pytest.raises(sqlite3.IntegrityError, match="flags are append-only"):
        db.execute("UPDATE ipo_quality_flags SET severity='info'")
    with pytest.raises(sqlite3.IntegrityError, match="rows may not be deleted"):
        db.execute("DELETE FROM ipo_quality_flags")


def test_foreign_keys_are_enforced(ipo_db):
    with pytest.raises(sqlite3.IntegrityError, match="FOREIGN KEY"):
        ipo_db.execute("INSERT INTO ipo_issues (issuer_id, first_evidence_item_id, created_at) VALUES (999, 999, ?)",
                       (TS,))
