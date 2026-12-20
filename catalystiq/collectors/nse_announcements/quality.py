"""Data-quality flag detectors.

Flags are *assessments about* an announcement, stored in a separate table so
the source evidence is never touched. A detector never changes a timestamp;
it only records that something looks unusual, with the evidence. Flags are
versioned (DETECTOR_VERSION) so improved detectors can add rows later without
rewriting history.
"""
from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import date, datetime, timedelta

from .models import Announcement
from .parser import IST

DETECTOR_VERSION = 1

_FUTURE_TOLERANCE = timedelta(minutes=5)
_HALF_DAY = timedelta(hours=12)
_HALF_DAY_TOLERANCE = timedelta(minutes=3)

# Timestamps NSE embeds in attachment file names:
_FN_DMY = re.compile(r"(?<!\d)(\d{2})(\d{2})(\d{4})(\d{2})(\d{2})(\d{2})(?!\d)")        # ddmmyyyyHHMMSS
_FN_YMD = re.compile(r"(?<!\d)(20\d{2})(\d{2})(\d{2})_(\d{2})(\d{2})(\d{2})\d{0,3}(?!\d)")  # yyyymmdd_HHMMSS[mmm]


@dataclass(frozen=True)
class QualityFlag:
    flag: str
    severity: str            # info | warning | error
    detail: dict | None = None


def filename_time(link: str | None) -> datetime | None:
    """Naive timestamp embedded in the link's file name, or None."""
    if not link:
        return None
    name = link.rsplit("/", 1)[-1]
    for pattern, order in ((_FN_DMY, "dmy"), (_FN_YMD, "ymd")):
        for m in pattern.finditer(name):
            g = [int(x) for x in m.groups()]
            try:
                return (datetime(g[2], g[1], g[0], g[3], g[4], g[5]) if order == "dmy"
                        else datetime(g[0], g[1], g[2], g[3], g[4], g[5]))
            except ValueError:
                continue
    return None


def detect_flags(a: Announcement, first_seen_at: datetime) -> list[QualityFlag]:
    """Return every quality flag that applies to `a` (first_seen_at: aware UTC)."""
    flags: list[QualityFlag] = []
    pub = a.published_at

    if a.published_at_raw is None:
        flags.append(QualityFlag("ts_missing", "warning", {"note": "feed gave no pubDate"}))
    elif pub is None:
        flags.append(QualityFlag("ts_unparseable", "warning", {"raw": a.published_at_raw}))

    if isinstance(pub, datetime):
        if a.published_precision == "second" and (pub.hour, pub.minute, pub.second) == (0, 0, 0):
            flags.append(QualityFlag("ts_midnight_exact", "info", {
                "raw": a.published_at_raw,
                "note": "exactly 00:00:00; the source may know only the date"}))

        fn = filename_time(a.link)
        if fn is not None:
            delta = pub.replace(tzinfo=None) - fn
            if abs(delta - _HALF_DAY) <= _HALF_DAY_TOLERANCE:
                flags.append(QualityFlag("ts_filename_12h_discrepancy", "info", {
                    "published_at_raw": a.published_at_raw,
                    "filename_time": fn.isoformat(timespec="seconds"),
                    "delta_seconds": int(delta.total_seconds()),
                    "note": ("filename time is about 12h earlier than pubDate. UNVERIFIED hypothesis: "
                             "the filename may use a 12-hour clock. published_at is left unchanged."),
                }))

        if pub > first_seen_at + _FUTURE_TOLERANCE:
            flags.append(QualityFlag("ts_future_dated", "warning", {
                "published_at": a.published_at_iso, "first_seen_at": first_seen_at.isoformat()}))
    elif isinstance(pub, date):
        if pub > first_seen_at.astimezone(IST).date():
            flags.append(QualityFlag("ts_future_dated", "warning", {
                "published_at": a.published_at_iso, "first_seen_at": first_seen_at.isoformat()}))

    if a.title_raw is None:
        flags.append(QualityFlag("title_missing", "info"))
    elif a.company_name_clean is not None and a.company_name_clean != a.title_raw:
        flags.append(QualityFlag("title_has_suffix", "info", {"title_raw": a.title_raw,
                                                              "company_name_clean": a.company_name_clean}))
    if a.link is None:
        flags.append(QualityFlag("link_missing", "info"))
    if a.description is None:
        flags.append(QualityFlag("description_missing", "info"))
    return flags
