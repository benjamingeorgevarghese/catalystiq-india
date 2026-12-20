"""Builders shared by the Step 2 test suites (all databases live in tmp_path)."""
import sqlite3
from pathlib import Path

from catalystiq.collectors.nse_announcements.parser import parse_feed
from catalystiq.database.migrations.m0001_baseline import BASELINE_STATEMENTS

T1 = "2026-11-23T05:31:59.349620+00:00"
T2 = "2026-11-23T06:05:15.204660+00:00"


def _item(title, link, desc, pub):
    return (f"<item><title>{title}</title><link>{link}</link><description>{desc}</description>"
            f"<pubDate>{pub}</pubDate></item>")


# (feed, fetched_at, xml item) - every shape the migration/flag logic must handle
V0_ITEMS = [
    ("Online_announcements", T1, _item("Alpha Industries Limited",
        "https://nsearchives.nseindia.com/corporate/ALPHA_23112026104555_x.pdf",
        "Alpha has informed the Exchange regarding results. |SUBJECT: Updates", "23-Nov-2026 10:47:02")),
    ("Online_announcements", T1, _item("UTI Annual Interval Fund - I", "",
        "NAV is Rs. 37.3448. |SUBJECT: Declaration of NAV", "23-Nov-2026 10:47:00")),
    ("Corporate_action", T1, _item("Interarch Building Solutions Limited - Ex-Date: 30-Nov-2026",
        "https://www.nseindia.com/companies-listing/corporate-filings-actions",
        "SERIES:EQ |PURPOSE:FACE VALUE SPLIT |FACE VALUE:10 |RECORD DATE:30-Nov-2026", "23-Nov-2026 10:11:55")),
    ("Sast_Regulation29", T1, _item("Teamlease Services Limited", "https://x/y.pdf",
        "NAME(S)OF THE ACQUIRER : Mr A", "20-Nov-2026 18:34")),
    ("Annual_Reports", T1, _item("Fusion CX Limited", "https://x/ar.pdf", "AS ON DATE : 22-NOV-26", "")),
    ("Voting_Results", T1, _item("Karma Energy Limited",
        "https://nsearchives.nseindia.com/corporate/VOTE_21112026020449_WEB.xml",
        "MEETING DATE : 18-NOV-2026", "21-Nov-2026 14:04:23")),
    ("Circulars", T2, _item("Revoke of Temporary Suspension", "https://x/c.pdf", "circular",
        "Sat, 21 Nov 2026 00:00:00 +0530")),
    ("Board_Meetings", T2, _item("Zeta Limited", "https://x/z.xml", "Board Meeting Intimation",
        "sometime on Monday")),
]
# fetch_log rows: Voting_Results is deliberately AMBIGUOUS (two rows, same feed+timestamp).
V0_FETCHES = [("Online_announcements", T1), ("Corporate_action", T1), ("Sast_Regulation29", T1),
              ("Annual_Reports", T1), ("Voting_Results", T1), ("Voting_Results", T1),
              ("Circulars", T2), ("Board_Meetings", T2)]


def make_v0_db(path: Path) -> Path:
    """A Step-1-shaped database (user_version 0) holding V0_ITEMS, with gappy ids."""
    conn = sqlite3.connect(str(path))
    for stmt in BASELINE_STATEMENTS:
        conn.execute(stmt)
    for i, (feed, ts) in enumerate(V0_FETCHES, start=1):
        conn.execute("INSERT INTO fetch_log (feed_name,url,fetched_at,status,items_seen,items_new) "
                     "VALUES (?,?,?,?,?,?)", (feed, f"https://nsearchives.nseindia.com/{feed}.xml", ts, "ok", 1, 1))
    for n, (feed, ts, xml) in enumerate(V0_ITEMS):
        a = parse_feed(f"<rss><channel>{xml}</channel></rss>", feed).items[0]
        conn.execute(
            """INSERT INTO announcements (id, dedup_key, company_name, symbol, category, description, link,
               published_at, published_at_raw, source_feed, fetched_at, raw_item)
               VALUES (?,?,?,?,?,?,?,?,?,?,?,?)""",
            (10 * (n + 1) + 3, a.dedup_key, a.title_raw, None, a.category, a.description, a.link,
             a.published_at_iso, a.published_at_raw, feed, ts, a.raw_item))    # ids 13, 23, 33 ... (gaps)
    conn.commit()
    conn.close()
    return path


def rows(path, sql, params=()):
    conn = sqlite3.connect(str(path))
    conn.row_factory = sqlite3.Row
    try:
        return conn.execute(sql, params).fetchall()
    finally:
        conn.close()
