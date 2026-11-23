"""Central settings for the announcement collector.

Nothing here is secret. Values are plain constants so they are easy to
audit; a later phase can override them from environment variables.
"""
from pathlib import Path

# SQLite file location (kept out of git via .gitignore).
DB_PATH = Path(__file__).resolve().parent.parent / "data" / "catalystiq.db"

# Official NSE pages/feeds. Discovery only trusts hosts in OFFICIAL_HOSTS.
RSS_INDEX_URL = "https://www.nseindia.com/rss-feed"
RSS_BASE_URL = "https://nsearchives.nseindia.com/content/RSS/"
OFFICIAL_HOSTS = {"nsearchives.nseindia.com", "www.nseindia.com"}

# Feeds collected by default (names are the XML file stems on NSE's site).
DEFAULT_FEEDS = [
    "Online_announcements",
    "Board_Meetings",
    "Financial_Results",
    "Corporate_action",
]

# Feed timestamps are naive local exchange time.
EXCHANGE_TZ = "Asia/Kolkata"

# HTTP behaviour.
USER_AGENT = "CatalystIQ-India/0.1 (personal research tool; RSS reader)"
REQUEST_TIMEOUT_S = 20
MAX_RETRIES = 3

# Response size limits, enforced independently while streaming:
#  - compressed: bytes received on the wire (before gzip/deflate decoding)
#  - decompressed: bytes after decoding (defends against decompression bombs)
# The largest NSE feed observed in the audit was ~77 KB decompressed.
MAX_COMPRESSED_BYTES = 2 * 1024 * 1024
MAX_DECOMPRESSED_BYTES = 5 * 1024 * 1024
BACKOFF_BASE_S = 2.0

# A feed whose <lastBuildDate> is older than this is flagged "stale".
# NSE advertises ttl=5 minutes, so 30 minutes means something is wrong.
STALE_AFTER_MINUTES = 30
