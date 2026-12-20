"""Triggers/constraints: source evidence is immutable; processing history is append-only."""
import sqlite3
from datetime import datetime, timezone

import pytest

from catalystiq.collectors.nse_announcements.parser import parse_feed
from catalystiq.database import AnnouncementRepository, create_database
from tests.conftest import SAMPLE_RSS

NOW = datetime(2026, 11, 23, 6, 0, tzinfo=timezone.utc)


@pytest.fixture
def db():
    conn = create_database(":memory:")
    repo = AnnouncementRepository(conn)
    a = parse_feed(SAMPLE_RSS, "Online_announcements").items[0]
    s = repo.record_sighting(a, fetch_id=None, seen_at=NOW)
    repo.commit()
    return conn, s.announcement_id


@pytest.mark.parametrize("col, value", [
    ("dedup_key", "x"), ("dedup_version", 2), ("title_raw", "x"), ("description", "x"), ("link", "x"),
    ("published_at_raw", "x"), ("raw_item", "x"), ("source_feed", "x"),
    ("first_seen_at", "2000-01-01T00:00:00.000000+00:00"), ("first_seen_fetch_id", 1), ("id", 999)])
def test_source_and_first_seen_fields_are_immutable(db, col, value):
    conn, ann_id = db
    with pytest.raises(sqlite3.IntegrityError, match="immutable"):
        conn.execute(f"UPDATE announcements SET {col}=? WHERE id=?", (value, ann_id))


def test_derived_columns_and_last_seen_remain_updatable(db):
    conn, ann_id = db
    conn.execute("UPDATE announcements SET category='Reclassified', company_name_clean='X', parser_version=3, "
                 "attributes_json='[]', last_seen_at='2026-11-23T07:00:00.000000+00:00' WHERE id=?", (ann_id,))
    assert conn.execute("SELECT category, parser_version FROM announcements WHERE id=?", (ann_id,)).fetchone()[:] == ("Reclassified", 3)


def test_announcements_cannot_be_deleted(db):
    conn, ann_id = db
    with pytest.raises(sqlite3.IntegrityError, match="may not be deleted"):
        conn.execute("DELETE FROM announcements WHERE id=?", (ann_id,))


def test_published_at_and_precision_must_pair(db):
    conn, ann_id = db
    with pytest.raises(sqlite3.IntegrityError, match="CHECK"):
        conn.execute("UPDATE announcements SET published_precision=NULL WHERE id=?", (ann_id,))
    with pytest.raises(sqlite3.IntegrityError, match="CHECK"):
        conn.execute("UPDATE announcements SET published_precision='hour' WHERE id=?", (ann_id,))


def test_invalid_json_rejected(db):
    conn, ann_id = db
    with pytest.raises(sqlite3.IntegrityError, match="CHECK"):
        conn.execute("UPDATE announcements SET attributes_json='{not json' WHERE id=?", (ann_id,))


# -------------------------------------------------------------- processing history
def attempt(conn, ann_id, n, status="started", stage="classification", ver="v1"):
    conn.execute("INSERT INTO announcement_processing (announcement_id, stage, processor_version, attempt_no, "
                 "status, started_at) VALUES (?,?,?,?,?,?)", (ann_id, stage, ver, n, status, "2026-11-23T06:10:00Z"))


def test_failed_attempt_then_successful_retry_both_preserved(db):
    conn, ann_id = db
    attempt(conn, ann_id, 1, "failed")
    attempt(conn, ann_id, 2, "succeeded")
    got = conn.execute("SELECT attempt_no, status FROM announcement_processing ORDER BY attempt_no").fetchall()
    assert [tuple(r) for r in got] == [(1, "failed"), (2, "succeeded")]


def test_duplicate_attempt_number_rejected(db):
    conn, ann_id = db
    attempt(conn, ann_id, 1)
    with pytest.raises(sqlite3.IntegrityError, match="UNIQUE"):
        attempt(conn, ann_id, 1)


def test_started_attempt_can_finish_once_then_is_frozen(db):
    conn, ann_id = db
    attempt(conn, ann_id, 1)
    conn.execute("UPDATE announcement_processing SET status='succeeded', processed_at='2026-11-23T06:11:00Z', "
                 "output_json='{\"ok\":true}' WHERE announcement_id=? AND attempt_no=1", (ann_id,))
    with pytest.raises(sqlite3.IntegrityError, match="finished attempt cannot be modified"):
        conn.execute("UPDATE announcement_processing SET output_json='{}' WHERE attempt_no=1")


def test_processing_identity_immutable_and_no_delete(db):
    conn, ann_id = db
    attempt(conn, ann_id, 1)
    with pytest.raises(sqlite3.IntegrityError, match="identity fields are immutable"):
        conn.execute("UPDATE announcement_processing SET attempt_no=5")
    with pytest.raises(sqlite3.IntegrityError, match="may not be deleted"):
        conn.execute("DELETE FROM announcement_processing")


def test_processing_status_and_foreign_key_enforced(db):
    conn, ann_id = db
    with pytest.raises(sqlite3.IntegrityError):
        attempt(conn, ann_id, 1, "weird")
    with pytest.raises(sqlite3.IntegrityError, match="FOREIGN KEY"):
        attempt(conn, 99999, 1)


def test_collector_side_repository_never_writes_processing(db):
    conn, ann_id = db
    repo = AnnouncementRepository(conn)
    for a in parse_feed(SAMPLE_RSS, "Board_Meetings").items:
        repo.record_sighting(a, fetch_id=None, seen_at=NOW)
    assert conn.execute("SELECT count(*) FROM announcement_processing").fetchone()[0] == 0
