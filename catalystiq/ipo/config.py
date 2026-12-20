"""Settings for the IPO module. Nothing here is secret."""
from __future__ import annotations

from pathlib import Path
from zoneinfo import ZoneInfo

ROOT = Path(__file__).resolve().parents[2]

# The IPO database is its own file, never the announcement collector's database.
IPO_DB_PATH = ROOT / "data" / "ipo.db"
IPO_BACKUP_DIR = ROOT / "data" / "backups" / "ipo"

# The official NSE RSS feeds the watcher reads. NSE's RSS page invites feed readers to
# fetch its feeds automatically. NSE web pages and its /api endpoints are never automated.
IPO_FEEDS: dict[str, str] = {
    "Offer_Documents": "https://nsearchives.nseindia.com/content/RSS/Offer_Documents.xml",
    "Circulars": "https://nsearchives.nseindia.com/content/RSS/Circulars.xml",
}
ALLOWED_FETCH_URLS = frozenset(IPO_FEEDS.values())

# Documents that feed items link to are registered only when they are on this host (over
# https). I1 never downloads them; see decision D1 in the design.
DOCUMENT_HOST = "nsearchives.nseindia.com"

# How each feed's item list behaves, as observed on 2026-12-15. Used for gap detection.
#   rolling: the latest N items whatever their date (Offer_Documents: 17 items back to 30-Sep)
#   daily:   today's items only, starting over at midnight IST (Circulars: 32 items, all today)
FEED_WINDOWS = {"Offer_Documents": "rolling", "Circulars": "daily"}

EXCHANGE_TZ = ZoneInfo("Asia/Kolkata")

# A feed whose lastBuildDate is older than this is recorded as "stale", the same rule the
# announcement collector uses (NSE advertises ttl=5 minutes).
STALE_AFTER_MINUTES = 30

# SQLite header application_id 'IPO1': marks a file as a CatalystIQ IPO database, so IPO
# code refuses any other database, including the main one.
IPO_APPLICATION_ID = int.from_bytes(b"IPO1", "big")

# Bump when the watcher's run logic changes (stored on every fetch row).
WATCHER_VERSION = 1

# ---------------------------------------------------------------- documents (phase I2)
# Documents are downloaded only when the owner asks (decision D1), only from links the watcher
# registered from NSE's feeds, one at a time. Each file is stored unchanged in a folder beside
# the IPO database (data/ipo_files/, outside git), named by its SHA-256.
FILES_DIRNAME = "ipo_files"
DOWNLOAD_PAUSE_S = 5.0                     # between two downloads in one batch
MAX_DOCUMENTS_PER_BATCH = 10               # one command never asks NSE for more than this
MAX_DOCUMENT_BYTES = 80 * 1024 * 1024      # per downloaded file, and per PDF inside a zip
MAX_ZIP_MEMBERS = 50
MAX_ZIP_TOTAL_BYTES = 300 * 1024 * 1024    # a zip's contents once unpacked
REFUSAL_WAIT_HOURS = 1                     # after NSE refuses a download, no new batch for this long
