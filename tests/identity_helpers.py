"""Shared builders for the Phase B1 identity tests. Every database lives in tmp_path or memory."""
import json
import sqlite3
from datetime import datetime, timezone
from pathlib import Path

from catalystiq.collectors.nse_announcements import AnnouncementCollector
from catalystiq.collectors.nse_announcements.http_client import FetchResult
from catalystiq.collectors.nse_announcements.parser import PARSER_VERSION, parse_feed
from catalystiq.collectors.nse_announcements.quality import DETECTOR_VERSION, detect_flags
from catalystiq.database import AnnouncementRepository
from catalystiq.database import migrator
from catalystiq.database.migrations import MIGRATIONS

FIXTURES = Path(__file__).resolve().parent / "fixtures" / "corporate_action"
MANIFEST = json.loads((FIXTURES / "MANIFEST.json").read_text())
BUILDS = {f["file"].split("_")[0]: f for f in MANIFEST["files"]}          # build1 / build2 / build3
CA_URL = "https://nsearchives.nseindia.com/content/RSS/Corporate_action.xml"
CA_LINK = "https://www.nseindia.com/companies-listing/corporate-filings-actions"


def build_bytes(build: str) -> bytes:
    return (FIXTURES / BUILDS[build]["file"]).read_bytes()


def build_time(build: str) -> datetime:
    return datetime.fromisoformat(BUILDS[build]["fetched_at_utc"])


class StubFetcher:
    """Serves one fixed document (no network)."""
    def __init__(self, content: bytes):
        self.content = content

    def get(self, url):
        return FetchResult(self.content, 200, len(self.content), "identity")


def collect(repo, build_or_bytes, at: datetime, feed: str = "Corporate_action"):
    content = build_bytes(build_or_bytes) if isinstance(build_or_bytes, str) else build_or_bytes
    return AnnouncementCollector(StubFetcher(content), repo, now=lambda: at).collect_feed(feed, CA_URL)


def ca_item(company, purpose, ex_date="25-Nov-2026", record_date=None, face="1",
            pub="23-Nov-2026 10:11:55", link=CA_LINK, title=None, description=None, extra=""):
    """A Corporate_action <item> shaped exactly like the real feed."""
    title = title if title is not None else f"{company} - Ex-Date: {ex_date}"
    description = description if description is not None else (
        f"SERIES:EQ |PURPOSE:{purpose} |FACE VALUE:{face} |RECORD DATE:{record_date or ex_date} "
        f"|BOOK CLOSURE START DATE:- |BOOK CLOSURE END DATE:-")
    link_xml = f"<link>{link}</link>" if link is not None else ""
    return (f"<item> \n<title>{title} \n</title>{link_xml} \n<description>{description}</description> \n"
            f"<pubDate>{pub}</pubDate> {extra}\n</item>")


def feed_doc(*items: str, built="23-Nov-2026 10:01:00") -> bytes:
    return (f'<?xml version="1.0"?> \n<rss version="2.0"> \n<channel> \n<title>t</title> \n'
            f"<lastBuildDate>{built}</lastBuildDate> \n" + " \n".join(items) + "\n</channel> \n</rss> \n").encode()


def q(conn, sql, *params):
    return conn.execute(sql, params).fetchall()


# ---------------------------------------------------------------- a v2-era database
def make_v2_db(path: Path) -> sqlite3.Connection:
    """Create a database at schema v2 exactly as Step 2 left it (migrations 1-2 only)."""
    conn = sqlite3.connect(str(path), isolation_level=None)
    migrator._run_in_transaction(conn, [m for m in MIGRATIONS if m.version <= 2], None)
    conn.execute("PRAGMA user_version=2")
    conn.isolation_level = ""
    return conn


def v2_store_build(conn: sqlite3.Connection, build: str, ids: list[int] | None = None) -> int:
    """Store a build the way the Step 2 (v2) collector did: algorithm 1 only, one row per new key.

    `ids` forces the real announcement ids so the tests mirror data/catalystiq.db.
    """
    at = build_time(build)
    seen = at.isoformat(timespec="microseconds")
    fid = conn.execute("INSERT INTO fetch_log (feed_name, url, fetched_at, status, items_seen, items_new, "
                       "parser_version) VALUES ('Corporate_action', ?, ?, 'ok', 0, 0, ?)",
                       (CA_URL, seen, PARSER_VERSION)).lastrowid
    new = 0
    items = parse_feed(build_bytes(build), "Corporate_action").items
    for n, a in enumerate(items):
        cur = conn.execute(
            """INSERT INTO announcements (id, dedup_key, dedup_version, title_raw, description, link,
                   published_at_raw, raw_item, source_feed, company_name_clean, category, attributes_json,
                   title_attributes_json, published_at, published_precision, published_format, feed_symbol,
                   parser_version, first_seen_at, last_seen_at, first_seen_fetch_id)
               VALUES (?,?,1,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?) ON CONFLICT(dedup_key) DO NOTHING""",
            (ids[n] if ids else None, a.dedup_key, a.title_raw, a.description, a.link, a.published_at_raw,
             a.raw_item, a.source_feed, a.company_name_clean, a.category,
             json.dumps([list(p) for p in a.attributes]), json.dumps([list(p) for p in a.title_attributes]),
             a.published_at_iso, a.published_precision, a.published_format, None, PARSER_VERSION,
             seen, seen, fid))
        if cur.rowcount:
            new += 1
            ann_id = cur.lastrowid
            for f in detect_flags(a, at):
                conn.execute("INSERT INTO announcement_quality_flags (announcement_id, flag, severity, detail_json,"
                             " detector_version, detected_at) VALUES (?,?,?,?,?,?)",
                             (ann_id, f.flag, f.severity, json.dumps(f.detail) if f.detail else None,
                              DETECTOR_VERSION, seen))
        else:
            ann_id = conn.execute("SELECT id FROM announcements WHERE dedup_key=?", (a.dedup_key,)).fetchone()[0]
        conn.execute("""INSERT INTO announcement_sources VALUES (?,?,?,?,?,?)
                        ON CONFLICT(announcement_id, feed_name) DO UPDATE SET last_seen_at=excluded.last_seen_at,
                        last_seen_fetch_id=excluded.last_seen_fetch_id""",
                     (ann_id, "Corporate_action", seen, seen, fid, fid))
    conn.execute("UPDATE fetch_log SET items_seen=?, items_new=? WHERE id=?", (len(items), new, fid))
    conn.commit()
    return fid


REAL_IDS = {"build1": BUILDS["build1"]["stored_announcement_ids"],
            "build2": BUILDS["build2"]["stored_announcement_ids"]}


def make_legacy_db(path: Path) -> Path:
    """v2 database holding the real historical situation: rows 182-187 then 466-472 (6 copies + 1 new)."""
    conn = make_v2_db(path)
    v2_store_build(conn, "build1", REAL_IDS["build1"])
    v2_store_build(conn, "build2", REAL_IDS["build2"])
    conn.close()
    return path


def open_repo(path: Path) -> AnnouncementRepository:
    from catalystiq.database import connect
    return AnnouncementRepository(connect(path))


UTC = timezone.utc
