"""0003 - record identity and variants (Phase B1).

Adds, without altering `announcements`:
  feed_policies               which identity algorithm a feed uses + what its pubDate means
  announcement_identity_keys  (namespace, key) -> owning announcement; append-only
  announcement_variants       every distinct raw form observed, with its own pubDate and sightings
and one column on fetch_log (items_new_variants).

Backfill (deterministic, from stored verbatim fields only):
  * every announcement's existing dedup_key is registered under nse_item_v1, unchanged;
  * every eligible Corporate_action row gets its corporate_action_content_v2 key; rows that
    share a key form a group whose owner is the EARLIEST row (lowest id = first seen);
    later rows of the group keep their own algorithm-1 identity and are flagged
    `historical_content_duplicate` (an assessment; nothing is deleted or re-keyed);
  * one variant per announcement, copied from the row and its announcement_sources entry.

Module-level step functions are called through module globals so tests can
inject a failure at a precise point.
"""
from __future__ import annotations

import hashlib
import json
import sqlite3
from datetime import datetime, timezone

MIGRATION_ACTOR = "migration:0003"

CA_POLICY_EVIDENCE = (
    "Observed, not confirmed by NSE. Three builds of the Corporate_action feed (lastBuildDate "
    "23-Nov-2026 10:01:00, 12:00:59 and 18:00:54 IST): every item in a build carries one shared pubDate "
    "(10:11:55, 12:11:55, 06:11:49) that changes with each rebuild while title, link and description stay "
    "byte-identical. It is therefore not a per-announcement publication time. "
    "See docs/timestamp_anomalies.md section 3 and tests/fixtures/corporate_action/.")

POLICIES_DDL = """
CREATE TABLE feed_policies (
  id                  INTEGER PRIMARY KEY,
  feed_name           TEXT NOT NULL,
  dedup_algorithm     INTEGER NOT NULL CHECK (dedup_algorithm IN (1, 2)),
  identity_namespace  TEXT NOT NULL,
  pubdate_semantics   TEXT NOT NULL CHECK (pubdate_semantics IN
                        ('announcement_publication', 'feed_generation', 'unknown')),
  semantics_basis     TEXT NOT NULL CHECK (semantics_basis IN ('documented', 'observed', 'assumed')),
  evidence            TEXT NOT NULL,
  decided_by          TEXT NOT NULL,
  effective_from      TEXT NOT NULL,
  superseded_at       TEXT,
  -- algorithm 2 is feed-specific: the schema itself refuses it for any other feed
  CHECK (dedup_algorithm = 1 OR feed_name = 'Corporate_action'),
  CHECK ((dedup_algorithm = 1 AND identity_namespace = 'nse_item_v1') OR
         (dedup_algorithm = 2 AND identity_namespace = 'corporate_action_content_v2')),
  UNIQUE (feed_name, effective_from)
)"""

IDENTITY_KEYS_DDL = """
CREATE TABLE announcement_identity_keys (
  namespace        TEXT NOT NULL CHECK (namespace IN ('nse_item_v1', 'corporate_action_content_v2')),
  key              TEXT NOT NULL CHECK (length(key) = 64),
  announcement_id  INTEGER NOT NULL REFERENCES announcements(id),
  registered_at    TEXT NOT NULL,
  registered_by    TEXT NOT NULL,
  fetch_id         INTEGER REFERENCES fetch_log(id),
  PRIMARY KEY (namespace, key)
)"""

VARIANTS_DDL = """
CREATE TABLE announcement_variants (
  id                   INTEGER PRIMARY KEY,
  announcement_id      INTEGER NOT NULL REFERENCES announcements(id),
  feed_name            TEXT NOT NULL,
  raw_item             TEXT NOT NULL,
  raw_item_sha256      TEXT NOT NULL CHECK (length(raw_item_sha256) = 64),
  published_at_raw     TEXT,
  item_key_v1          TEXT NOT NULL CHECK (length(item_key_v1) = 64),
  pubdate_semantics    TEXT NOT NULL CHECK (pubdate_semantics IN
                         ('announcement_publication', 'feed_generation', 'unknown')),
  semantics_policy_id  INTEGER REFERENCES feed_policies(id),
  first_seen_at        TEXT NOT NULL,
  last_seen_at         TEXT NOT NULL,
  first_seen_fetch_id  INTEGER REFERENCES fetch_log(id),
  last_seen_fetch_id   INTEGER REFERENCES fetch_log(id),
  UNIQUE (announcement_id, feed_name, raw_item_sha256)
)"""

INDEXES = [
    "CREATE UNIQUE INDEX idx_policy_current ON feed_policies(feed_name) WHERE superseded_at IS NULL",
    "CREATE INDEX idx_idkeys_announcement ON announcement_identity_keys(announcement_id)",
    "CREATE INDEX idx_variants_announcement ON announcement_variants(announcement_id)",
]

TRIGGERS = [
    # feed_policies: decisions are history. Only closing the current one is allowed.
    """CREATE TRIGGER trg_policy_no_delete BEFORE DELETE ON feed_policies
       BEGIN SELECT RAISE(ABORT, 'feed_policies: policies may not be deleted'); END""",
    """CREATE TRIGGER trg_policy_immutable BEFORE UPDATE ON feed_policies
       WHEN OLD.superseded_at IS NOT NULL
         OR NEW.id IS NOT OLD.id OR NEW.feed_name IS NOT OLD.feed_name
         OR NEW.dedup_algorithm IS NOT OLD.dedup_algorithm
         OR NEW.identity_namespace IS NOT OLD.identity_namespace
         OR NEW.pubdate_semantics IS NOT OLD.pubdate_semantics
         OR NEW.semantics_basis IS NOT OLD.semantics_basis OR NEW.evidence IS NOT OLD.evidence
         OR NEW.decided_by IS NOT OLD.decided_by OR NEW.effective_from IS NOT OLD.effective_from
       BEGIN SELECT RAISE(ABORT, 'feed_policies: only superseded_at of the current policy may be set'); END""",
    # identity keys: append-only
    """CREATE TRIGGER trg_idkeys_no_update BEFORE UPDATE ON announcement_identity_keys
       BEGIN SELECT RAISE(ABORT, 'announcement_identity_keys: keys are append-only'); END""",
    """CREATE TRIGGER trg_idkeys_no_delete BEFORE DELETE ON announcement_identity_keys
       BEGIN SELECT RAISE(ABORT, 'announcement_identity_keys: keys are append-only'); END""",
    # a corporate_action_content_v2 key may only point at a Corporate_action announcement
    """CREATE TRIGGER trg_idkeys_v2_scope BEFORE INSERT ON announcement_identity_keys
       WHEN NEW.namespace = 'corporate_action_content_v2'
        AND (SELECT source_feed FROM announcements WHERE id = NEW.announcement_id) IS NOT 'Corporate_action'
       BEGIN SELECT RAISE(ABORT, 'announcement_identity_keys: corporate_action_content_v2 is Corporate_action-only'); END""",
    # variants: the observed form is immutable; only the latest sighting may advance
    """CREATE TRIGGER trg_variants_immutable
       BEFORE UPDATE OF id, announcement_id, feed_name, raw_item, raw_item_sha256, published_at_raw,
                        item_key_v1, pubdate_semantics, semantics_policy_id, first_seen_at,
                        first_seen_fetch_id ON announcement_variants
       BEGIN SELECT RAISE(ABORT, 'announcement_variants: observed forms are immutable'); END""",
    """CREATE TRIGGER trg_variants_no_delete BEFORE DELETE ON announcement_variants
       BEGIN SELECT RAISE(ABORT, 'announcement_variants: variants may not be deleted'); END""",
]


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="microseconds")


def sha256_text(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def create_policies(conn) -> int:
    """Create feed_policies and seed the one evidence-backed policy; returns its id."""
    conn.execute(POLICIES_DDL)
    cur = conn.execute(
        """INSERT INTO feed_policies (feed_name, dedup_algorithm, identity_namespace, pubdate_semantics,
               semantics_basis, evidence, decided_by, effective_from)
           VALUES ('Corporate_action', 2, 'corporate_action_content_v2', 'feed_generation', 'observed', ?, ?, ?)""",
        (CA_POLICY_EVIDENCE, "user-approved Phase B1 (2026-11-24)", _now_iso()))
    return cur.lastrowid


def create_identity_keys(conn) -> None:
    """Register every existing identity; add algorithm-2 keys for eligible Corporate_action rows."""
    from catalystiq.collectors.nse_announcements.identity import algorithm2_for

    conn.execute(IDENTITY_KEYS_DDL)
    now = _now_iso()
    conn.execute(
        """INSERT INTO announcement_identity_keys (namespace, key, announcement_id, registered_at, registered_by, fetch_id)
           SELECT 'nse_item_v1', dedup_key, id, ?, ?, first_seen_fetch_id FROM announcements ORDER BY id""",
        (now, MIGRATION_ACTOR))
    owners: dict[str, int] = {}
    for ann_id, title, link, desc, raw, fetch_id in conn.execute(
            "SELECT id, title_raw, link, description, raw_item, first_seen_fetch_id FROM announcements "
            "WHERE source_feed = 'Corporate_action' ORDER BY id").fetchall():
        decision = algorithm2_for("Corporate_action", title, link, desc, raw)
        if decision.key is None:
            continue                                     # stays algorithm-1-only (flag added below)
        if decision.key in owners:
            continue                                     # a later copy; the earliest row owns the key
        owners[decision.key] = ann_id
        conn.execute(
            "INSERT INTO announcement_identity_keys VALUES ('corporate_action_content_v2', ?, ?, ?, ?, ?)",
            (decision.key, ann_id, now, MIGRATION_ACTOR, fetch_id))


def create_variants(conn, ca_policy_id: int) -> None:
    """One variant per existing announcement: its stored raw form, pubDate and sightings."""
    conn.execute(VARIANTS_DDL)
    conn.row_factory = sqlite3.Row
    try:
        for r in conn.execute(
                """SELECT a.id, a.source_feed, a.raw_item, a.published_at_raw, a.dedup_key,
                          s.first_seen_at, s.last_seen_at, s.first_seen_fetch_id, s.last_seen_fetch_id
                   FROM announcements a JOIN announcement_sources s
                     ON s.announcement_id = a.id AND s.feed_name = a.source_feed
                   ORDER BY a.id""").fetchall():
            is_ca = r["source_feed"] == "Corporate_action"
            conn.execute(
                """INSERT INTO announcement_variants (announcement_id, feed_name, raw_item, raw_item_sha256,
                       published_at_raw, item_key_v1, pubdate_semantics, semantics_policy_id,
                       first_seen_at, last_seen_at, first_seen_fetch_id, last_seen_fetch_id)
                   VALUES (?,?,?,?,?,?,?,?,?,?,?,?)""",
                (r["id"], r["source_feed"], r["raw_item"], sha256_text(r["raw_item"]), r["published_at_raw"],
                 r["dedup_key"], "feed_generation" if is_ca else "unknown", ca_policy_id if is_ca else None,
                 r["first_seen_at"], r["last_seen_at"], r["first_seen_fetch_id"], r["last_seen_fetch_id"]))
    finally:
        conn.row_factory = None


def flag_historical_rows(conn) -> None:
    """Assessments only: mark later copies, and CA rows algorithm 2 could not identify."""
    from catalystiq.collectors.nse_announcements.identity import algorithm2_for
    from catalystiq.collectors.nse_announcements.quality import DETECTOR_VERSION

    now = _now_iso()
    for ann_id, title, link, desc, raw, pub_raw in conn.execute(
            "SELECT id, title_raw, link, description, raw_item, published_at_raw FROM announcements "
            "WHERE source_feed = 'Corporate_action' ORDER BY id").fetchall():
        decision = algorithm2_for("Corporate_action", title, link, desc, raw)
        if decision.key is None:
            flag, detail = "identity_algorithm2_ineligible", {"reason": decision.reason}
        else:
            found = conn.execute(
                "SELECT k.announcement_id, a.published_at_raw FROM announcement_identity_keys k "
                "JOIN announcements a ON a.id = k.announcement_id "
                "WHERE k.namespace = 'corporate_action_content_v2' AND k.key = ?", (decision.key,)).fetchone()
            if found is None:
                raise VerificationFailed(f"announcement {ann_id}: its algorithm-2 key is not registered "
                                         f"(no owner in its content group)")
            owner, owner_pub = found
            if owner == ann_id:
                continue
            flag, detail = "historical_content_duplicate", {
                "owner_announcement_id": owner, "namespace": "corporate_action_content_v2", "key": decision.key,
                "differs_only_in": "pubDate", "owner_published_at_raw": owner_pub, "published_at_raw": pub_raw,
                "note": ("stored under algorithm 1 before algorithm 2 existed; kept as original evidence. "
                         "The owner holds the algorithm-2 identity; event linking is Phase B2.")}
        conn.execute(
            "INSERT INTO announcement_quality_flags (announcement_id, flag, severity, detail_json, "
            "detector_version, detected_at) VALUES (?,?,?,?,?,?)",
            (ann_id, flag, "info", json.dumps(detail, ensure_ascii=False), DETECTOR_VERSION, now))


def extend_fetch_log_and_finish(conn) -> None:
    conn.execute("ALTER TABLE fetch_log ADD COLUMN items_new_variants INTEGER")
    for stmt in INDEXES + TRIGGERS:
        conn.execute(stmt)


def up(conn) -> None:
    policy_id = create_policies(conn)
    create_identity_keys(conn)
    create_variants(conn, policy_id)
    flag_historical_rows(conn)
    extend_fetch_log_and_finish(conn)


class VerificationFailed(RuntimeError):
    pass


def _expect(label: str, got, want=0) -> tuple[str, str]:
    if got != want:
        raise VerificationFailed(f"{label}: expected {want}, got {got}")
    return (label, "ok" if want == 0 else f"ok ({got})")


def _table_diff(conn, table: str, key: str) -> int:
    """Rows of pre.<table> missing or different in main.<table> (every pre column compared)."""
    cols = [r[1] for r in conn.execute(f"PRAGMA pre.table_info({table})")]
    diff = " OR ".join(f"p.{c} IS NOT m.{c}" for c in cols)
    return conn.execute(f"SELECT count(*) FROM pre.{table} p LEFT JOIN main.{table} m ON m.{key} = p.{key} "
                        f"WHERE m.{key} IS NULL OR {diff}").fetchone()[0]


def verify(conn, has_pre: bool) -> list[tuple[str, str]]:
    """Preservation and backfill checks; raising aborts and rolls back the migration."""
    from catalystiq.collectors.nse_announcements.identity import algorithm2_for
    from catalystiq.collectors.nse_announcements.models import compute_dedup_key

    q = lambda sql, *p: conn.execute(sql, p).fetchone()[0]   # noqa: E731
    n_ann = q("SELECT count(*) FROM announcements")
    out = []
    # Compare with `pre` only when the backup was already at v2 (a v0 -> v3 upgrade is covered by
    # 0002's own preservation checks; v0 tables have different columns).
    pre_is_v2 = has_pre and q("SELECT count(*) FROM pre.sqlite_master WHERE type='table' "
                              "AND name='announcement_sources'") == 1
    if pre_is_v2:
        out += [
            _expect("announcement count equals pre-migration", n_ann, q("SELECT count(*) FROM pre.announcements")),
            _expect("announcements: every row identical in every column", _table_diff(conn, "announcements", "id")),
            _expect("fetch_log: every original column identical", _table_diff(conn, "fetch_log", "id")),
            _expect("fetch_log count equals pre-migration",
                    q("SELECT count(*) FROM fetch_log"), q("SELECT count(*) FROM pre.fetch_log")),
            _expect("announcement_sources identical",
                    q("SELECT count(*) FROM (SELECT * FROM pre.announcement_sources EXCEPT "
                      "SELECT * FROM main.announcement_sources)")
                    + abs(q("SELECT count(*) FROM pre.announcement_sources")
                          - q("SELECT count(*) FROM main.announcement_sources"))),
            _expect("announcement_quality_flags: every pre-existing flag identical",
                    _table_diff(conn, "announcement_quality_flags", "id")),
            _expect("announcement_quality_flags: only identity flags were added",
                    q("SELECT count(*) FROM announcement_quality_flags WHERE id NOT IN "
                      "(SELECT id FROM pre.announcement_quality_flags) AND flag NOT IN "
                      "('historical_content_duplicate','identity_algorithm2_ineligible')")),
            _expect("announcement_processing identical", _table_diff(conn, "announcement_processing", "id")
                    + abs(q("SELECT count(*) FROM announcement_processing")
                          - q("SELECT count(*) FROM pre.announcement_processing"))),
        ]
    bad = sum(1 for r in conn.execute("SELECT title_raw, published_at_raw, link, description, dedup_key "
                                      "FROM announcements") if compute_dedup_key(*r[:4]) != r[4])
    out.append(_expect("every dedup_key still recomputes under algorithm 1", bad))
    out.append(_expect("no row uses dedup_version other than 1 yet",
                       q("SELECT count(*) FROM announcements WHERE dedup_version <> 1")))
    out.append(_expect("nse_item_v1 keys registered = announcements", q(
        "SELECT count(*) FROM announcement_identity_keys WHERE namespace='nse_item_v1'"), n_ann))
    out.append(_expect("every row's own dedup_key is registered to itself", q(
        "SELECT count(*) FROM announcements a LEFT JOIN announcement_identity_keys k ON k.namespace='nse_item_v1' "
        "AND k.key=a.dedup_key AND k.announcement_id=a.id WHERE k.key IS NULL")))
    out.append(_expect("no corporate_action_content_v2 key points outside Corporate_action", q(
        "SELECT count(*) FROM announcement_identity_keys k JOIN announcements a ON a.id=k.announcement_id "
        "WHERE k.namespace='corporate_action_content_v2' AND a.source_feed <> 'Corporate_action'")))

    # recompute algorithm 2 independently and compare with what was registered
    groups: dict[str, list[int]] = {}
    for ann_id, title, link, desc, raw in conn.execute(
            "SELECT id, title_raw, link, description, raw_item FROM announcements "
            "WHERE source_feed='Corporate_action' ORDER BY id"):
        d = algorithm2_for("Corporate_action", title, link, desc, raw)
        if d.key:
            groups.setdefault(d.key, []).append(ann_id)
    registered = dict(conn.execute("SELECT key, announcement_id FROM announcement_identity_keys "
                                   "WHERE namespace='corporate_action_content_v2'").fetchall())
    expected = {k: min(ids) for k, ids in groups.items()}
    out.append(_expect("algorithm-2 keys: one per content group, owned by its earliest row",
                       int(registered != expected)))
    out.append(_expect("corporate_action_content_v2 keys registered", len(registered), len(expected)))
    copies = sum(len(ids) - 1 for ids in groups.values())
    out.append(_expect("historical_content_duplicate flags = later copies in groups", q(
        "SELECT count(*) FROM announcement_quality_flags WHERE flag='historical_content_duplicate'"), copies))
    # every group member must be identical apart from pubDate / raw form
    differing = sum(1 for ids in groups.values() if len(ids) > 1 and q(
        f"SELECT count(DISTINCT title_raw || char(31) || ifnull(link,'') || char(31) || description) "
        f"FROM announcements WHERE id IN ({','.join(map(str, ids))})") != 1)
    out.append(_expect("group members have byte-identical title/link/description", differing))

    out.append(_expect("one variant per announcement", q("SELECT count(*) FROM announcement_variants"), n_ann))
    out.append(_expect("variants reproduce raw_item, pubDate, key and first sighting", q(
        "SELECT count(*) FROM announcements a LEFT JOIN announcement_variants v ON v.announcement_id=a.id "
        "WHERE v.id IS NULL OR v.raw_item IS NOT a.raw_item OR v.published_at_raw IS NOT a.published_at_raw "
        "OR v.item_key_v1 IS NOT a.dedup_key OR v.feed_name IS NOT a.source_feed "
        "OR v.first_seen_at IS NOT a.first_seen_at OR v.first_seen_fetch_id IS NOT a.first_seen_fetch_id")))
    bad_sha = sum(1 for raw, sha in conn.execute("SELECT raw_item, raw_item_sha256 FROM announcement_variants")
                  if sha256_text(raw) != sha)
    out.append(_expect("variant raw_item_sha256 correct", bad_sha))
    out.append(_expect("Corporate_action variants classified feed_generation, others unknown", q(
        "SELECT count(*) FROM announcement_variants WHERE (feed_name='Corporate_action') <> "
        "(pubdate_semantics='feed_generation') OR (pubdate_semantics='unknown') <> (semantics_policy_id IS NULL)")))
    out.append(_expect("seeded policy: Corporate_action, algorithm 2, feed_generation (observed)", q(
        "SELECT count(*) FROM feed_policies WHERE superseded_at IS NULL AND feed_name='Corporate_action' "
        "AND dedup_algorithm=2 AND pubdate_semantics='feed_generation' AND semantics_basis='observed'"), 1))
    out.append(_expect("no other feed policy exists (all other feeds stay on algorithm 1)",
                       q("SELECT count(*) FROM feed_policies"), 1))
    return out
