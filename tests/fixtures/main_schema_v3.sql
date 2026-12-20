-- Main CatalystIQ database schema at user_version 3 (migrations m0001-m0003).
-- Pinned by tests/test_isolation_guards.py. Regenerate only as part of an approved
-- main-database migration (the next one is m0004, Phase B2).

-- index idx_ann_company (on announcements)
CREATE INDEX idx_ann_company   ON announcements(company_name_clean);

-- index idx_ann_feed_seen (on announcements)
CREATE INDEX idx_ann_feed_seen ON announcements(source_feed, first_seen_at);

-- index idx_ann_published (on announcements)
CREATE INDEX idx_ann_published ON announcements(published_at);

-- index idx_idkeys_announcement (on announcement_identity_keys)
CREATE INDEX idx_idkeys_announcement ON announcement_identity_keys(announcement_id);

-- index idx_policy_current (on feed_policies)
CREATE UNIQUE INDEX idx_policy_current ON feed_policies(feed_name) WHERE superseded_at IS NULL;

-- index idx_variants_announcement (on announcement_variants)
CREATE INDEX idx_variants_announcement ON announcement_variants(announcement_id);

-- table announcement_identity_keys (on announcement_identity_keys)
CREATE TABLE announcement_identity_keys (
  namespace        TEXT NOT NULL CHECK (namespace IN ('nse_item_v1', 'corporate_action_content_v2')),
  key              TEXT NOT NULL CHECK (length(key) = 64),
  announcement_id  INTEGER NOT NULL REFERENCES announcements(id),
  registered_at    TEXT NOT NULL,
  registered_by    TEXT NOT NULL,
  fetch_id         INTEGER REFERENCES fetch_log(id),
  PRIMARY KEY (namespace, key)
);

-- table announcement_processing (on announcement_processing)
CREATE TABLE announcement_processing (
  id                INTEGER PRIMARY KEY,
  announcement_id   INTEGER NOT NULL REFERENCES announcements(id),
  stage             TEXT NOT NULL,
  processor_version TEXT NOT NULL,
  attempt_no        INTEGER NOT NULL CHECK (attempt_no >= 1),
  status            TEXT NOT NULL CHECK (status IN ('started','succeeded','failed','skipped')),
  started_at        TEXT NOT NULL,
  processed_at      TEXT,
  error             TEXT,
  output_json       TEXT CHECK (output_json IS NULL OR json_valid(output_json)),
  UNIQUE (announcement_id, stage, processor_version, attempt_no)
);

-- table announcement_quality_flags (on announcement_quality_flags)
CREATE TABLE announcement_quality_flags (
  id               INTEGER PRIMARY KEY,
  announcement_id  INTEGER NOT NULL REFERENCES announcements(id),
  flag             TEXT NOT NULL,
  severity         TEXT NOT NULL CHECK (severity IN ('info','warning','error')),
  detail_json      TEXT CHECK (detail_json IS NULL OR json_valid(detail_json)),
  detector_version INTEGER NOT NULL,
  detected_at      TEXT NOT NULL,
  UNIQUE (announcement_id, flag, detector_version)
);

-- table announcement_sources (on announcement_sources)
CREATE TABLE announcement_sources (
  announcement_id       INTEGER NOT NULL REFERENCES announcements(id),
  feed_name             TEXT NOT NULL,
  first_seen_at         TEXT NOT NULL,
  last_seen_at          TEXT NOT NULL,
  first_seen_fetch_id   INTEGER REFERENCES fetch_log(id),
  last_seen_fetch_id    INTEGER REFERENCES fetch_log(id),
  PRIMARY KEY (announcement_id, feed_name)
);

-- table announcement_variants (on announcement_variants)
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
);

-- table announcements (on announcements)
CREATE TABLE "announcements" (
  id                    INTEGER PRIMARY KEY,
  dedup_key             TEXT NOT NULL UNIQUE,
  dedup_version         INTEGER NOT NULL CHECK (dedup_version >= 1),
  -- (1) VERBATIM SOURCE - immutable
  title_raw             TEXT,
  description           TEXT,
  link                  TEXT,
  published_at_raw      TEXT,
  raw_item              TEXT NOT NULL,
  source_feed           TEXT NOT NULL,
  -- (2) DERIVED FROM SOURCE - re-derivable from raw_item
  company_name_clean    TEXT,
  category              TEXT,
  attributes_json       TEXT CHECK (attributes_json IS NULL OR json_valid(attributes_json)),
  title_attributes_json TEXT CHECK (title_attributes_json IS NULL OR json_valid(title_attributes_json)),
  published_at          TEXT,
  published_precision   TEXT CHECK (published_precision IN ('second','minute','date')),
  published_format      TEXT,
  feed_symbol           TEXT,
  parser_version        INTEGER NOT NULL,
  -- (3) COLLECTOR OBSERVATION (UTC)
  first_seen_at         TEXT NOT NULL,
  last_seen_at          TEXT NOT NULL,
  first_seen_fetch_id   INTEGER REFERENCES fetch_log(id),
  CHECK ((published_at IS NULL) = (published_precision IS NULL))
);

-- table feed_policies (on feed_policies)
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
);

-- table fetch_log (on fetch_log)
CREATE TABLE fetch_log (
        id               INTEGER PRIMARY KEY AUTOINCREMENT,
        feed_name        TEXT NOT NULL,
        url              TEXT NOT NULL,
        fetched_at       TEXT NOT NULL,
        status           TEXT NOT NULL,
        http_status      INTEGER,
        items_seen       INTEGER NOT NULL DEFAULT 0,
        items_new        INTEGER NOT NULL DEFAULT 0,
        items_rejected   INTEGER NOT NULL DEFAULT 0,
        feed_built_at    TEXT,
        error            TEXT
    , error_kind TEXT, bytes_compressed INTEGER, bytes_decoded INTEGER, duration_ms INTEGER, oldest_item_at TEXT, newest_item_at TEXT, items_without_timestamp INTEGER, parser_version INTEGER, items_new_variants INTEGER);

-- table schema_migrations (on schema_migrations)
CREATE TABLE schema_migrations (
    version INTEGER PRIMARY KEY, name TEXT NOT NULL, checksum TEXT NOT NULL, applied_at TEXT NOT NULL);

-- trigger trg_ann_no_delete (on announcements)
CREATE TRIGGER trg_ann_no_delete BEFORE DELETE ON announcements
       BEGIN SELECT RAISE(ABORT, 'announcements: rows may not be deleted'); END;

-- trigger trg_ann_source_immutable (on announcements)
CREATE TRIGGER trg_ann_source_immutable
       BEFORE UPDATE OF id, dedup_key, dedup_version, title_raw, description, link,
                        published_at_raw, raw_item, source_feed, first_seen_at,
                        first_seen_fetch_id ON announcements
       BEGIN SELECT RAISE(ABORT, 'announcements: source/observation fields are immutable'); END;

-- trigger trg_idkeys_no_delete (on announcement_identity_keys)
CREATE TRIGGER trg_idkeys_no_delete BEFORE DELETE ON announcement_identity_keys
       BEGIN SELECT RAISE(ABORT, 'announcement_identity_keys: keys are append-only'); END;

-- trigger trg_idkeys_no_update (on announcement_identity_keys)
CREATE TRIGGER trg_idkeys_no_update BEFORE UPDATE ON announcement_identity_keys
       BEGIN SELECT RAISE(ABORT, 'announcement_identity_keys: keys are append-only'); END;

-- trigger trg_idkeys_v2_scope (on announcement_identity_keys)
CREATE TRIGGER trg_idkeys_v2_scope BEFORE INSERT ON announcement_identity_keys
       WHEN NEW.namespace = 'corporate_action_content_v2'
        AND (SELECT source_feed FROM announcements WHERE id = NEW.announcement_id) IS NOT 'Corporate_action'
       BEGIN SELECT RAISE(ABORT, 'announcement_identity_keys: corporate_action_content_v2 is Corporate_action-only'); END;

-- trigger trg_policy_immutable (on feed_policies)
CREATE TRIGGER trg_policy_immutable BEFORE UPDATE ON feed_policies
       WHEN OLD.superseded_at IS NOT NULL
         OR NEW.id IS NOT OLD.id OR NEW.feed_name IS NOT OLD.feed_name
         OR NEW.dedup_algorithm IS NOT OLD.dedup_algorithm
         OR NEW.identity_namespace IS NOT OLD.identity_namespace
         OR NEW.pubdate_semantics IS NOT OLD.pubdate_semantics
         OR NEW.semantics_basis IS NOT OLD.semantics_basis OR NEW.evidence IS NOT OLD.evidence
         OR NEW.decided_by IS NOT OLD.decided_by OR NEW.effective_from IS NOT OLD.effective_from
       BEGIN SELECT RAISE(ABORT, 'feed_policies: only superseded_at of the current policy may be set'); END;

-- trigger trg_policy_no_delete (on feed_policies)
CREATE TRIGGER trg_policy_no_delete BEFORE DELETE ON feed_policies
       BEGIN SELECT RAISE(ABORT, 'feed_policies: policies may not be deleted'); END;

-- trigger trg_proc_final_frozen (on announcement_processing)
CREATE TRIGGER trg_proc_final_frozen
       BEFORE UPDATE ON announcement_processing WHEN OLD.status <> 'started'
       BEGIN SELECT RAISE(ABORT, 'announcement_processing: a finished attempt cannot be modified'); END;

-- trigger trg_proc_identity_immutable (on announcement_processing)
CREATE TRIGGER trg_proc_identity_immutable
       BEFORE UPDATE OF announcement_id, stage, processor_version, attempt_no, started_at
       ON announcement_processing
       BEGIN SELECT RAISE(ABORT, 'announcement_processing: identity fields are immutable'); END;

-- trigger trg_proc_no_delete (on announcement_processing)
CREATE TRIGGER trg_proc_no_delete BEFORE DELETE ON announcement_processing
       BEGIN SELECT RAISE(ABORT, 'announcement_processing: attempts may not be deleted'); END;

-- trigger trg_variants_immutable (on announcement_variants)
CREATE TRIGGER trg_variants_immutable
       BEFORE UPDATE OF id, announcement_id, feed_name, raw_item, raw_item_sha256, published_at_raw,
                        item_key_v1, pubdate_semantics, semantics_policy_id, first_seen_at,
                        first_seen_fetch_id ON announcement_variants
       BEGIN SELECT RAISE(ABORT, 'announcement_variants: observed forms are immutable'); END;

-- trigger trg_variants_no_delete (on announcement_variants)
CREATE TRIGGER trg_variants_no_delete BEFORE DELETE ON announcement_variants
       BEGIN SELECT RAISE(ABORT, 'announcement_variants: variants may not be deleted'); END;
