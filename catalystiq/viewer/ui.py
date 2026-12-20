"""Design system for the CatalystIQ viewer: palette, global stylesheet and HTML building blocks.

Every page is assembled from these pieces so the whole app shares one look.
NSE text is external data: everything placed into HTML goes through `esc()`, and only
https:// links are ever rendered as links.
"""
from __future__ import annotations

import html
import json
import os
from urllib.parse import quote
from contextlib import contextmanager
from datetime import date, datetime, timedelta
from pathlib import Path

import streamlit as st

from catalystiq import config
from catalystiq.viewer import queries as Q

HERE = Path(__file__).resolve().parent
ASSETS = HERE / "assets"

# ---------------------------------------------------------------- palette
# A light "paper" workspace framed by a navy sidebar. Dark text on light reads best in daylight, and it
# matches the market tools this sits beside (NSE, Screener, Kite all default to light).
# Checked: every text ink clears WCAG AA (4.5:1) on every surface it sits on; status icons and chart marks
# clear 3:1 on white. SERIES are the dataviz-validated light steps in fixed order (band, chroma, colour-blind
# and normal-vision separation all pass on white); four of them are under 3:1, so a series colour only
# ever appears beside a text label, never alone.
BG, SURFACE, SURFACE_2, SURFACE_3 = "#F3F5F8", "#FFFFFF", "#F6F8FA", "#EDF0F4"
LINE, LINE_2 = "#E4E8EE", "#D5DBE3"
INK, INK_2, INK_3 = "#0F1B2D", "#46536A", "#5F6B82"
ACCENT, ACCENT_INK, ACCENT_DEEP = "#2370CD", "#1B64BE", "#1757AC"   # fills, text links, hover
GOOD, WARN, CRITICAL = "#12A150", "#C27C00", "#DC3C3D"                # status icons, always with a label
SIDEBAR = {"bg": "#0F1B2D", "hover": "#17263B", "active": "#1C2E47", "line": "#22324A", "ink": "#F3F6FA",
           "ink-2": "#C3CDDA", "ink-3": "#8C9AB0", "accent": "#6AABF1",
           "good": "#3FCB5B", "warn": "#FBB315", "critical": "#F26B6B"}
SERIES = ("#257de0", "#f47230", "#00b894", "#f2a600", "#ee7fac", "#008a17", "#6a4ce2", "#ec4647")
BAR, BAR_HOVER = SERIES[0], ACCENT_DEEP                               # single-series charts
RAMP = ("#9dc8f7", "#519ced", "#2370cd", "#0f4a96")                   # sequential blue: more = darker
FONT = "-apple-system, BlinkMacSystemFont, 'Segoe UI', Inter, Roboto, 'Helvetica Neue', Arial, sans-serif"
MONO = "'SF Mono', ui-monospace, Menlo, 'JetBrains Mono', Consolas, monospace"

TOKENS = {"bg": BG, "surface": SURFACE, "surface-2": SURFACE_2, "surface-3": SURFACE_3, "line": LINE,
          "line-2": LINE_2, "ink": INK, "ink-2": INK_2, "ink-3": INK_3, "accent": ACCENT, "accent-ink": ACCENT_INK,
          "accent-deep": ACCENT_DEEP, "good": GOOD, "warn": WARN, "critical": CRITICAL,
          "info-bg": "#EEF5FE", "info-line": "#CFE2FB", "warn-bg": "#FFF7E8", "warn-line": "#F3DDB1",
          "shadow": "0 1px 2px rgba(15,27,45,.05), 0 1px 3px rgba(15,27,45,.04)",
          **{f"ramp-{i + 1}": c for i, c in enumerate(RAMP)},
          **{f"sb-{k}": v for k, v in SIDEBAR.items()}}

# Sections, in the order they appear in the sidebar: (page file, label, icon, what it is for).
SECTIONS = {
    "Research": [
        ("today.py", "Today", ":material/today:", "New filings and what's ahead"),
        ("filings.py", "Filings", ":material/manage_search:", "Search and read every filing"),
        ("corporate_actions.py", "Corporate actions", ":material/event_upcoming:", "Dividends & splits by ex-date"),
    ],
    "IPO": [
        ("ipos.py", "IPOs", ":material/rocket_launch:", "IPO facts, dates and sources"),
    ],
    "Evaluation": [
        ("labelling.py", "Label filings", ":material/label:", "Build the AI answer key"),
        ("ai_review.py", "Review AI suggestions", ":material/fact_check:", "Check the AI's calls"),
    ],
    "Data": [
        ("data_status.py", "Data status", ":material/monitor_heart:", "Is the data complete?"),
    ],
}

FEED_LABELS = {"Online_announcements": "Announcements", "Board_Meetings": "Board meetings",
               "Financial_Results": "Financial results", "Corporate_action": "Corporate actions"}
FEED_COLORS = {feed: SERIES[i] for i, feed in enumerate(config.DEFAULT_FEEDS)}
KIND_COLORS = {kind: SERIES[i] for i, kind in enumerate(Q.ACTION_KINDS)}
TYPE_COLORS = {"Board meeting": FEED_COLORS["Board_Meetings"], "Ex-date": FEED_COLORS["Corporate_action"]}

SEMANTICS_NOTE = {
    "feed_generation": "On this feed NSE's time marks when the feed was rebuilt, not when the action was "
                       "announced (our observation; NSE has not confirmed it). Use first seen for timing.",
    "announcement_publication": "NSE's time is the publication time.",
    "unknown": "Shown exactly as NSE gives it. What NSE means by it is not yet confirmed.",
}


def db_path() -> str:
    return os.environ.get("CATALYSTIQ_DB", str(config.DB_PATH))


def feed_rank(feed: str | None) -> int:
    order = list(config.DEFAULT_FEEDS)
    return order.index(feed) if feed in order else len(order)


def feed_label(feed: str | None) -> str:
    return FEED_LABELS.get(feed or "", (feed or "Unknown feed").replace("_", " ").capitalize())


# ---------------------------------------------------------------- safety + formatting
def esc(value) -> str:
    return "" if value is None else html.escape(str(value), quote=True)


def safe_url(url) -> str | None:
    """Only plain https links are clickable; anything else is shown as text or not at all."""
    if not isinstance(url, str):
        return None
    u = url.strip()
    if not u.lower().startswith("https://") or len(u) > 2048 or any(c in u for c in " \"'<>`\\\n\r\t"):
        return None
    return u


def _dt(ts) -> datetime | None:
    return ts.astimezone(Q.IST) if isinstance(ts, datetime) else Q.to_ist(ts)


def day_month(d: date) -> str:
    return f"{d.day} {d:%b}"


def short_when(ts, now: datetime) -> str:
    """16:48 today, 'Yesterday', '23 Nov' this year, '23 Nov 2025' before."""
    dt = _dt(ts)
    if dt is None:
        return "—"
    today = now.astimezone(Q.IST).date()
    if dt.date() == today:
        return f"{dt:%H:%M}"
    if dt.date() == today - timedelta(days=1):
        return "Yesterday"
    return day_month(dt) if dt.year == today.year else f"{day_month(dt)} {dt.year}"


def time_cell(ts, now: datetime) -> str:
    """HH:MM, with the day underneath when it is not today (e.g. 16:48 / Yesterday)."""
    dt = _dt(ts)
    if dt is None:
        return '<span class="ciq-time">—</span>'
    day = short_when(dt, now)
    under = "" if day == f"{dt:%H:%M}" else f"<small>{esc(day)}</small>"
    return f'<span class="ciq-time">{dt:%H:%M}{under}</span>'


def when_label(ts, now: datetime) -> str:
    """16:48 today, otherwise the day and time: 'Yesterday, 16:48', '12 Dec, 16:48', '12 Dec 2025, 16:48'."""
    dt = _dt(ts)
    if dt is None:
        return "—"
    day = short_when(dt, now)
    return day if day == f"{dt:%H:%M}" else f"{day}, {dt:%H:%M}"


def full_when(ts) -> str:
    dt = _dt(ts)
    return "—" if dt is None else f"{day_month(dt)} {dt.year}, {dt:%H:%M:%S} IST"


def span(delta: timedelta) -> str:
    secs = abs(delta.total_seconds())
    if secs < 60:
        return f"{int(secs)} s"
    if secs < 3600:
        return f"{int(secs // 60)} min"
    if secs < 48 * 3600:
        h, m = int(secs // 3600), int(secs % 3600 // 60)
        return f"{h} h {m} min" if m and h < 10 else f"{h} h"
    return f"{int(secs // 86400)} days"


def ago(ts, now: datetime) -> str:
    dt = _dt(ts)
    if dt is None:
        return "never"
    delta = now - dt
    if delta.total_seconds() < 60:
        return "just now"
    return f"{span(delta)} ago"


def relative_day(d: date, today: date) -> str:
    n = (d - today).days
    return {0: "Today", 1: "Tomorrow", -1: "Yesterday"}.get(n, f"In {n} days" if n > 0 else f"{-n} days ago")


# ---------------------------------------------------------------- icons
# st.html removes inline <svg>, so each icon is drawn by CSS: the SVG below becomes a mask filled
# with the text colour (`ciq-ico-<name>`). Icons always sit beside a text label.
_P = 'fill="none" stroke="black" stroke-width="1.6" stroke-linecap="round" stroke-linejoin="round"'
ICONS = {
    "good": f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 16 16"><circle cx="8" cy="8" r="6.2" {_P}/><path d="M5.3 8.3l1.8 1.8 3.6-3.8" {_P}/></svg>',
    "warn": f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 16 16"><path d="M8 2.4l6.1 10.8H1.9z" {_P}/><path d="M8 6.6v3" {_P}/><circle cx="8" cy="11.5" r=".9" fill="black"/></svg>',
    "critical": f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 16 16"><circle cx="8" cy="8" r="6.2" {_P}/><path d="M5.9 5.9l4.2 4.2m0-4.2l-4.2 4.2" {_P}/></svg>',
    "info": f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 16 16"><circle cx="8" cy="8" r="6.2" {_P}/><path d="M8 7.4v3.6" {_P}/><circle cx="8" cy="5.1" r=".9" fill="black"/></svg>',
    "chevron": f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 16 16"><path d="M6 3.8l4.2 4.2L6 12.2" {_P}/></svg>',
    "external": f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 16 16"><path d="M9.5 2.5h4v4M13.5 2.5 7.8 8.2M12 9.5v3a1 1 0 0 1-1 1H3.5a1 1 0 0 1-1-1V5a1 1 0 0 1 1-1h3" {_P}/></svg>',
}


def icon(name: str) -> str:
    return f'<i class="ciq-ico ciq-ico-{name}" aria-hidden="true"></i>'


def _icon_css() -> str:
    rules = [".ciq-ico{display:inline-block;width:14px;height:14px;flex:none;background-color:currentColor;"
             "-webkit-mask:var(--ico) center/contain no-repeat;mask:var(--ico) center/contain no-repeat}"]
    rules += [f'.ciq-ico-{name}{{--ico:url("data:image/svg+xml,{quote(svg)}")}}' for name, svg in ICONS.items()]
    return "\n".join(rules)


# ---------------------------------------------------------------- small components (return HTML)
def status(level: str, label: str, title: str | None = None) -> str:
    t = f' title="{esc(title)}"' if title else ""
    return f'<span class="ciq-status ciq-{level}"{t}>{icon(level)}<span>{esc(label)}</span></span>'


def chip(label: str, color: str | None = None, title: str | None = None) -> str:
    dot = f'<i style="background:{color}"></i>' if color else ""
    t = f' title="{esc(title)}"' if title else ""
    return f'<span class="ciq-chip"{t}>{dot}{esc(label)}</span>'


def feed_chip(feed: str) -> str:
    return chip(feed_label(feed), FEED_COLORS.get(feed, INK_3))


def kind_chip(kind: str) -> str:
    return chip(kind, KIND_COLORS.get(kind, INK_3))


def page_header(title: str, subtitle: str = "", eyebrow: str = "") -> str:
    return ('<div class="ciq-ph">'
            + (f'<div class="ciq-eyebrow">{esc(eyebrow)}</div>' if eyebrow else "")
            + f'<div class="ciq-title" role="heading" aria-level="1">{esc(title)}</div>'
            + (f'<p class="ciq-sub">{esc(subtitle)}</p>' if subtitle else "") + "</div>")


def sync_level(last_fetch_at, now: datetime) -> str:
    dt = _dt(last_fetch_at)
    if dt is None:
        return "critical"
    age = now - dt
    return "good" if age <= timedelta(minutes=30) else "warn" if age <= timedelta(hours=24) else "critical"


def kpis(tiles: list[tuple[str, str, str]]) -> str:
    """Stat tiles: (label, value, foot-HTML). Foot is trusted HTML built by the caller with esc()."""
    cells = "".join(f'<div class="ciq-stat"><div class="ciq-stat-label">{esc(label)}</div>'
                    f'<div class="ciq-stat-value">{esc(value)}</div><div class="ciq-stat-foot">{foot}</div></div>'
                    for label, value, foot in tiles)
    return f'<div class="ciq-kpis">{cells}</div>'


def card_header(title: str, meta_html: str = "") -> str:
    return (f'<div class="ciq-card-h"><div class="ciq-card-title">{esc(title)}</div>'
            f'<div class="ciq-card-meta">{meta_html}</div></div>')


def empty(text: str) -> str:
    return f'<div class="ciq-empty">{icon("info")}<span>{esc(text)}</span></div>'


def callout(level: str, body_html: str) -> str:
    return f'<div class="ciq-callout ciq-{level}">{icon(level)}<div>{body_html}</div></div>'


def date_block(d: date, past: bool = False) -> str:
    return (f'<div class="ciq-date{" ciq-past" if past else ""}"><span class="m">{d:%b}</span>'
            f'<span class="d">{d.day}</span><span class="w">{d:%a}</span></div>')


# ---------------------------------------------------------------- larger components
def filing_rows(rows: list[dict], now: datetime) -> str:
    """Expandable filing list: click a row to read NSE's text, timing and the source link."""
    if not rows:
        return empty("No company filings collected yet.")
    out = []
    for r in rows:
        attrs = json.loads(r.get("attributes_json") or "[]")
        sentence = Q.free_text(attrs) or r.get("description") or ""
        subject = r.get("category") or Q.FEED_SUBJECT.get(r["source_feed"], "")
        meeting = Q.attr(attrs, "Meeting Date")
        url = safe_url(r.get("link"))
        facts = ([f'<span>Meeting date <b>{esc(meeting)}</b></span>'] if meeting else []) + [
            f'<span>NSE time <b>{esc(r.get("published_at_raw") or "none")}</b></span>',
            f'<span>First seen <b>{esc(full_when(r.get("first_seen_at")))}</b></span>']
        link = (f'<a class="ciq-link" href="{esc(url)}" target="_blank" rel="noopener noreferrer">'
                f'Source document {icon("external")}</a>' if url else
                '<span class="ciq-dim">No document link in the feed</span>')
        out.append(
            '<details class="ciq-row"><summary>'
            f'{time_cell(r.get("published_at") or r.get("first_seen_at"), now)}'
            f'<span class="ciq-main"><span class="ciq-co">{esc(r.get("company_name_clean") or r.get("title_raw") or "Untitled")}</span>'
            f'<span class="ciq-subj">{esc(subject)}</span></span>'
            f'{feed_chip(r["source_feed"])}<span class="ciq-chev">{icon("chevron")}</span></summary>'
            f'<div class="ciq-row-body"><p>{esc(sentence)}</p><div class="ciq-facts">{"".join(facts)}</div>'
            f'<div class="ciq-row-foot">{link}<span class="ciq-dim">#{int(r["id"])}</span></div></div></details>')
    return '<div class="ciq-list">' + "".join(out) + "</div>"


def agenda(events: list[dict], today: date) -> str:
    """Upcoming board meetings and ex-dates, one block per day. Filings for the same company,
    day and type are listed together; each filing stays its own record."""
    if not events:
        return empty("Nothing scheduled in the next 30 days in the data collected so far.")
    days: dict[date, dict[tuple[str, str], list[dict]]] = {}
    for e in events:
        days.setdefault(e["date"], {}).setdefault((e["type"], e["company"] or ""), []).append(e)
    blocks = []
    for d, groups in days.items():
        items = []
        for i, ((kind, company), evs) in enumerate(groups.items()):
            details = list(dict.fromkeys(e["detail"] for e in evs if e["detail"]))
            kinds = [k for k in evs[0]["kinds"] if k != "Other"]
            rel = f'<span class="ciq-ag-rel">{esc(relative_day(d, today))}</span>' if i == 0 else ""
            items.append(
                '<div class="ciq-ag-item">'
                f'<div class="ciq-ag-top"><span class="ciq-ag-type"><i style="background:{TYPE_COLORS.get(kind, INK_3)}"></i>'
                f'{esc(kind)}</span>{rel}</div>'
                f'<div class="ciq-ag-co">{esc(company)}</div>'
                + (f'<div class="ciq-ag-detail">{esc(" · ".join(details))}</div>' if details else "")
                + (f'<div class="ciq-ag-chips ciq-chips">{"".join(kind_chip(k) for k in kinds)}</div>' if kinds else "")
                + ("" if len(evs) == 1 else f'<div class="ciq-ag-note">{len(evs)} filings</div>')
                + "</div>")
        blocks.append(f'<div class="ciq-ag-day">{date_block(d)}<div class="ciq-ag-items">{"".join(items)}</div></div>')
    return '<div class="ciq-agenda">' + "".join(blocks) + "</div>"


def feed_state(f: dict) -> tuple[str, str, str]:
    """(level, label, explanation) for a feed's latest fetch."""
    built = _dt(f.get("feed_built_at"))
    if f["status"] == "error":
        return "critical", "Error", f"Last run failed: {f.get('error_kind') or f.get('error') or 'unknown error'}"
    if f["status"] == "stale":
        return ("warn", "Stale", f"NSE last rebuilt this feed {full_when(built)}; it is collected, "
                                 f"but may be behind." if built else "NSE has not rebuilt this feed recently.")
    return "good", "Current", "Collected and up to date with NSE's latest rebuild."


def feed_cards(health: list[dict], now: datetime) -> str:
    cards = []
    for f in sorted(health, key=lambda f: feed_rank(f["feed_name"])):
        level, label, why = feed_state(f)
        built = _dt(f.get("feed_built_at"))
        rows = [("Last run", ago(f["fetched_at"], now)),
                ("NSE rebuilt feed", short_when(built, now) if built else "not stated"),
                ("New in last run", f"{f['items_new']}"),
                ("Stored in total", f"{f['stored']:,}"),
                ("Runs · errors", f"{f['fetches']} · {f['errors']}")]
        dl = "".join(f"<dt>{esc(k)}</dt><dd>{esc(v)}</dd>" for k, v in rows)
        cards.append(
            f'<div class="ciq-fc ciq-fc-{level}">'
            f'<div class="ciq-fc-top"><span class="ciq-feed-name"><i style="background:{FEED_COLORS.get(f["feed_name"], INK_3)}">'
            f'</i>{esc(feed_label(f["feed_name"]))}</span>{status(level, label)}</div>'
            f'<div class="ciq-fc-num">{f["items_seen"]:,}<span>items in NSE\'s feed</span></div>'
            f'<dl class="ciq-dl">{dl}</dl><div class="ciq-fc-note">{esc(why)}</div></div>')
    return '<div class="ciq-feedgrid">' + "".join(cards) + "</div>"


def coverage(days: list[dict]) -> str:
    """One square per day, brighter = more collector runs (sequential blue). Hover a square for its count."""
    def level(n: int) -> int:
        return 0 if n == 0 else 1 if n == 1 else 2 if n <= 3 else 3 if n <= 7 else 4
    cells = []
    for i, d in enumerate(days):
        n = d["runs"]
        label = f"{day_month(d['day'])}: " + ("no collector run" if n == 0 else f"{n} run{'s' if n > 1 else ''}")
        today = " ciq-today" if i == len(days) - 1 else ""
        cells.append(f'<span class="ciq-cell l{level(n)}{today}" title="{esc(label)}" aria-label="{esc(label)}"></span>')
    legend = "".join(f'<i class="ciq-cell l{n}"></i>' for n in range(5))
    first = day_month(days[0]["day"]) if days else ""
    return (f'<div class="ciq-strip" style="grid-template-columns:repeat({len(days)},minmax(0,1fr))">{"".join(cells)}</div>'
            f'<div class="ciq-axis"><span>{esc(first)}</span><span class="ciq-legend">No run {legend} More runs</span>'
            f'<span>Today</span></div>')


def html_table(headers: list[str], rows: list[list[str]], mono: tuple[int, ...] = ()) -> str:
    head = "".join(f"<th>{esc(h)}</th>" for h in headers)
    body = "".join("<tr>" + "".join(f'<td{" class=mono" if i in mono else ""}>{esc(c)}</td>' for i, c in enumerate(r))
                   + "</tr>" for r in rows)
    return f'<table class="ciq-table"><thead><tr>{head}</tr></thead><tbody>{body}</tbody></table>'


def ca_row(a: dict, today: date) -> str:
    """One corporate action: date block, company, kinds, NSE's purpose verbatim, the other dates, countdown."""
    d = a["ex_date_parsed"]
    gap = (d - today).days if d else None
    rel = relative_day(d, today) if d else "Date not given"
    meta = [f"Ex-date {a['ex_date']}" if a.get("ex_date") else None,
            f"Record date {a['record_date']}" if a.get("record_date") not in (None, "", "-") else None,
            f"Face value {a['face_value']}" if a.get("face_value") not in (None, "", "-") else None,
            f"Series {a['series']}" if a.get("series") else None]
    block = date_block(d, past=gap is not None and gap < 0) if d else '<div class="ciq-date"><span class="d">?</span></div>'
    soon = " ciq-soon" if gap is not None and 0 <= gap <= 7 else ""
    stripe = KIND_COLORS.get((a["kinds"] or ["Other"])[0], INK_3)
    return (f'<div class="ciq-ca" style="border-left-color:{stripe}">{block}<div><div class="ciq-ca-top"><span class="ciq-co">{esc(a["company"])}</span>'
            f'{"".join(kind_chip(k) for k in a["kinds"])}</div>'
            f'<div class="ciq-ca-purpose">{esc(a.get("purpose") or "Purpose not given")}</div>'
            f'<div class="ciq-ca-meta">{esc(" · ".join(m for m in meta if m))}</div></div>'
            f'<div class="ciq-ca-when{soon}">{esc(rel)}</div></div>')


def footer() -> None:
    st.html('<div class="ciq-foot">Read-only view of the CatalystIQ database: nothing here changes the data. '
            'Research use only, not investment advice.</div>')


# ---------------------------------------------------------------- filing detail (dialog)
def filing_detail_html(d: dict, now: datetime) -> str:
    a = d["announcement"]
    sem = d["pubdate_semantics"]["pubdate_semantics"]
    parts = [f'<div class="ciq-d-head"><div class="ciq-chips">{feed_chip(a["source_feed"])}'
             + (chip(a["category"]) if a.get("category") else "")
             + f'</div><span class="ciq-d-id">#{int(a["id"])}</span></div>']
    if d["historical_copy_of"]:
        parts.append(callout("info", f"<b>Historical copy.</b> Stored twice before the duplicate fix; the same "
                                     f"announcement is #{int(d['historical_copy_of'])}. Kept unchanged as evidence."))
    if d["historical_copies"]:
        ids = ", ".join(f"#{int(i)}" for i in d["historical_copies"])
        parts.append(callout("info", f"<b>Earlier duplicate copies</b> of this announcement are kept as evidence: {ids}."))
    sentence = d["summary_text"] or a.get("description") or ""
    if sentence:
        parts.append(f'<p class="ciq-quote">{esc(sentence)}</p>')

    published, first = Q.to_ist(a.get("published_at")), _dt(a.get("first_seen_at"))
    lag = ""
    if sem != "feed_generation" and published and first:
        lag = (f"{span(first - published)} after NSE's time" if first >= published
               else f"{span(published - first)} before NSE's time (NSE's time is later)")
    feeds_seen = "".join(feed_chip(s["feed_name"]) for s in d["sources"])
    facts = [
        ("NSE time", f'<code>{esc(a.get("published_at_raw") or "none given")}</code>', esc(SEMANTICS_NOTE.get(sem, ""))),
        ("First seen by CatalystIQ", esc(full_when(a.get("first_seen_at"))), esc(lag)),
        ("Last seen", esc(full_when(a.get("last_seen_at"))), esc(f"{len(d['variants'])} form{'s' if len(d['variants']) != 1 else ''} seen")),
        ("Seen in", f'<div class="ciq-chips">{feeds_seen}</div>', ""),
    ]
    parts.append('<div class="ciq-grid2">' + "".join(
        f'<div class="ciq-fact"><div class="ciq-fact-k">{esc(k)}</div><div class="ciq-fact-v">{v}</div>'
        + (f'<div class="ciq-fact-n">{n}</div>' if n else "") + "</div>" for k, v, n in facts) + "</div>")

    fields = [(k, v) for k, v in d["title_attributes"] + d["attributes"] if k]
    if fields:
        parts.append('<div class="ciq-section">Fields NSE listed</div>'
                     + html_table(["Field", "Value"], [[k, v] for k, v in fields]))
    parts.append(f'<div class="ciq-section">Every form seen ({len(d["variants"])})</div>'
                 + html_table(["NSE time", "Feed", "First seen", "Last seen"],
                              [[v["published_at_raw"] or "—", feed_label(v["feed_name"]), full_when(v["first_seen_at"]),
                                full_when(v["last_seen_at"])] for v in d["variants"]], mono=(0,)))
    notes = [f for f in d["flags"] if f["label"]]
    if notes:
        parts.append('<div class="ciq-section">Quality notes</div><div class="ciq-chips">'
                     + "".join(chip(f["label"], {"warning": WARN, "error": CRITICAL}.get(f["severity"]),
                                    title=f["flag"]) for f in notes) + "</div>")
    return '<div class="ciq-detail">' + "".join(parts) + "</div>"


def _filing_body(ann_id: int) -> None:
    with database() as conn:
        d = Q.announcement_detail(conn, ann_id)
    if d is None:
        st.html(empty("This filing is not in the database."))
        return
    a = d["announcement"]
    st.html(filing_detail_html(d, Q.now_ist()))
    url = safe_url(a.get("link"))
    if url:
        st.link_button("Open source document", url, icon=":material/open_in_new:")
    with st.expander("Original XML and identity keys"):
        st.code(a["raw_item"] or "", language="xml", wrap_lines=True)
        st.dataframe(d["identity_keys"], hide_index=True, width="stretch")


def open_filing(ann_id: int, title: str | None = None) -> None:
    """Open the full record of one filing in a modal window."""
    st.dialog(title or f"Filing #{ann_id}", width="large")(_filing_body)(int(ann_id))


# ---------------------------------------------------------------- page scaffolding
@contextmanager
def database():
    """Read-only connection for one script run; shows a helpful screen instead of an error trace."""
    try:
        conn = Q.open_readonly(db_path())
    except Q.ViewerError as exc:
        missing = "not found" in str(exc)
        st.html(page_header("No data yet" if missing else "Database needs an upgrade",
                            "Collect the first batch of NSE filings, then reload this page." if missing else
                            "Upgrade the database once (a verified backup is taken first), then reload this page.",
                            eyebrow="CatalystIQ"))
        st.code("python3 -m catalystiq.collectors.nse_announcements" if missing else
                "python3 -m catalystiq.database migrate", language="bash")
        st.caption(str(exc))
        st.stop()
    try:
        yield conn
    finally:
        conn.close()


def header(title: str, subtitle: str, *, eyebrow: str = "") -> None:
    st.html(page_header(title, subtitle, eyebrow))


# ---------------------------------------------------------------- sidebar
def sync_card(last_fetch_at, current: int, total: int, now: datetime) -> str:
    """How fresh the data is: shown in the sidebar on every page."""
    dt = _dt(last_fetch_at)
    if dt is None:
        return ('<div class="ciq-sync ciq-critical"><div class="ciq-sync-top">'
                f'{icon("critical")}<span>Never synced</span></div>'
                '<div class="ciq-sync-sub">Run the collector to fetch NSE filings.</div></div>')
    level = sync_level(dt, now)
    when = f"{dt:%H:%M} IST" if dt.date() == now.astimezone(Q.IST).date() else f"{day_month(dt)}, {dt:%H:%M} IST"
    feeds = f"{current} of {total} feeds current" if total else "no feed data yet"
    return (f'<div class="ciq-sync ciq-{level}" title="Last collector run: {esc(full_when(dt))}">'
            f'<div class="ciq-sync-top">{icon(level)}<span>Synced <b>{esc(ago(dt, now))}</b></span></div>'
            f'<div class="ciq-sync-sub">Last run {esc(when)}<br>{esc(feeds.capitalize())}</div></div>')


def sidebar(nav: dict[str, list[tuple]], current) -> None:
    """Every section with one line on what it is for, then how fresh the data is."""
    with st.sidebar:
        for group, items in nav.items():
            st.html(f'<div class="ciq-nav-group">{esc(group)}</div>')
            for page, label, icon_name, description in items:
                here = page.url_path == current.url_path
                slug = label.lower().replace(" ", "-")
                with st.container(key=f"nav{'on' if here else ''}-{slug}", gap=None):
                    st.page_link(page, label=label, icon=icon_name)
                    st.html(f'<div class="ciq-nav-desc">{esc(description)}</div>')
        st.html('<div class="ciq-nav-group">Collection</div>')
        try:
            conn = Q.open_readonly(db_path())
        except Q.ViewerError:
            st.html(sync_card(None, 0, 0, Q.now_ist()))
            return
        try:
            s, health = Q.summary(conn), Q.feed_health(conn)
        finally:
            conn.close()
        st.html(sync_card(s["last_fetch_at"], sum(f["status"] == "ok" for f in health), len(health), Q.now_ist()))
        st.button("Refresh", icon=":material/refresh:", key="sb-refresh", width="stretch",
                  help="Reload every page from the database (the viewer never fetches from NSE itself)")


def inject_css() -> None:
    root = ":root{" + ";".join(f"--ciq-{k}:{v}" for k, v in TOKENS.items()) + f";--ciq-r:14px;--ciq-mono:{MONO};--ciq-font:{FONT}}}"
    st.html(f"<style>{root}\n{CSS}\n{_icon_css()}</style>")


CSS = """
/* chrome */
.stApp{background:var(--ciq-bg)}
[data-testid="stDecoration"]{display:none}
header[data-testid="stHeader"]{background:transparent;pointer-events:none}
header[data-testid="stHeader"] *{pointer-events:auto}
[data-testid="stMainBlockContainer"]{max-width:1240px;padding:2.6rem 2.5rem 4rem}
@media (max-width:640px){[data-testid="stMainBlockContainer"]{padding:3.75rem 1rem 3rem}}

/* sidebar */
section[data-testid="stSidebar"]{border-right:1px solid var(--ciq-sb-line)}
section[data-testid="stSidebar"][aria-expanded="true"]{width:276px!important;min-width:276px!important}
[data-testid="stSidebarHeader"]{padding:1.4rem 1.25rem .5rem}
[data-testid="stSidebarHeader"] img[data-testid="stSidebarLogo"],[data-testid="stSidebarHeader"] img{height:26px!important;
  width:auto!important;max-width:none!important}
[data-testid="stSidebarUserContent"]{padding:0 .75rem 2rem}
.ciq-nav-group{padding:14px 10px 6px;font-size:10.5px;font-weight:650;letter-spacing:.09em;text-transform:uppercase;
  color:var(--ciq-sb-ink-3)}
[class*="st-key-nav"]{position:relative;padding:8px 10px 9px;border-radius:10px;transition:background-color .12s ease}
[class*="st-key-nav"]:hover{background:var(--ciq-sb-hover)}
[class*="st-key-navon-"],[class*="st-key-navon-"]:hover{background:var(--ciq-sb-active)}
[class*="st-key-navon-"]::before{content:"";position:absolute;left:0;top:11px;bottom:11px;width:3px;border-radius:0 3px 3px 0;
  background:var(--ciq-sb-accent)}
[class*="st-key-nav"] .stElementContainer,[class*="st-key-nav"] [data-testid="stPageLink"],
[class*="st-key-nav"] [data-testid="stPageLink"]>div{position:static}
[class*="st-key-nav"] a[data-testid="stPageLink-NavLink"]{padding:0;margin:0;min-height:0;background:transparent!important;
  color:var(--ciq-sb-ink-2)!important;gap:10px}
[class*="st-key-nav"] a[data-testid="stPageLink-NavLink"] p,[class*="st-key-nav"] a[data-testid="stPageLink-NavLink"] span{
  color:inherit!important;font-size:14px;font-weight:550}
[class*="st-key-nav"] a[data-testid="stPageLink-NavLink"]::after{content:"";position:absolute;inset:0;border-radius:10px}
[class*="st-key-nav"] a[data-testid="stPageLink-NavLink"]:focus-visible::after{outline:2px solid var(--ciq-sb-accent);
  outline-offset:-2px}
[class*="st-key-navon-"] a[data-testid="stPageLink-NavLink"]{color:var(--ciq-sb-ink)!important}
[class*="st-key-navon-"] a[data-testid="stPageLink-NavLink"] [data-testid="stIconMaterial"]{color:var(--ciq-sb-accent)}
.ciq-nav-desc{padding-left:30px;margin-top:1px;font-size:12px;line-height:1.4;color:var(--ciq-sb-ink-3)}
.ciq-sync{margin:0 2px 10px;padding:12px 12px 11px;border:1px solid var(--ciq-sb-line);border-radius:12px;
  background:var(--ciq-sb-hover)}
.ciq-sync-top{display:flex;align-items:center;gap:8px;font-size:13px;color:var(--ciq-sb-ink-2)}
.ciq-sync-top b{color:var(--ciq-sb-ink);font-weight:600}
.ciq-sync-sub{margin-top:6px;font-size:12px;line-height:1.55;color:var(--ciq-sb-ink-3)}
.ciq-sync.ciq-good .ciq-ico{color:var(--ciq-sb-good)}.ciq-sync.ciq-warn .ciq-ico{color:var(--ciq-sb-warn)}
.ciq-sync.ciq-critical .ciq-ico{color:var(--ciq-sb-critical)}
.st-key-sb-refresh{padding:0 2px}

/* page header */
.ciq-ph{padding:0 0 6px}
.ciq-eyebrow{font-size:12px;font-weight:650;letter-spacing:.07em;text-transform:uppercase;color:var(--ciq-accent-ink);margin-bottom:8px}
.ciq-title{font-size:30px;line-height:1.12;font-weight:700;letter-spacing:-.025em;color:var(--ciq-ink)}
.ciq-sub{margin:8px 0 0;color:var(--ciq-ink-2);font-size:15px;line-height:1.5;max-width:760px}

/* status (icon + label; the label stays in text ink) */
.ciq-status{display:inline-flex;align-items:center;gap:6px;font-size:12.5px;font-weight:550;color:var(--ciq-ink-2);white-space:nowrap}
.ciq-good>.ciq-ico{color:var(--ciq-good)}.ciq-warn>.ciq-ico{color:var(--ciq-warn)}.ciq-critical>.ciq-ico{color:var(--ciq-critical)}
.ciq-info>.ciq-ico{color:var(--ciq-accent)}

/* stat tiles */
.ciq-kpis{display:grid;grid-template-columns:repeat(auto-fit,minmax(200px,1fr));gap:14px}
.ciq-stat{background:var(--ciq-surface);border:1px solid var(--ciq-line);border-radius:var(--ciq-r);padding:16px 18px 15px;
  box-shadow:var(--ciq-shadow)}
.ciq-stat-label{font-size:13px;font-weight:550;color:var(--ciq-ink-2)}
.ciq-stat-value{margin-top:8px;font-size:30px;line-height:1.05;font-weight:650;letter-spacing:-.02em;color:var(--ciq-ink);
  font-variant-numeric:tabular-nums}
.ciq-stat-foot{margin-top:9px;font-size:12.5px;color:var(--ciq-ink-3);white-space:nowrap;overflow:hidden;text-overflow:ellipsis}
.ciq-stat-foot b{color:var(--ciq-ink);font-weight:600}

/* side-by-side sections stack when the content area is too narrow for both */
[class*="st-key-split-"] [data-testid="stHorizontalBlock"]{flex-wrap:wrap;row-gap:1rem}
[class*="st-key-split-"] [data-testid="stColumn"]{width:auto!important;min-width:min(100%,340px)!important}
.st-key-split-main [data-testid="stColumn"]:first-child,.st-key-split-status [data-testid="stColumn"]:first-child{flex:1.5 1 460px!important}
.st-key-split-main [data-testid="stColumn"]:last-child,.st-key-split-status [data-testid="stColumn"]:last-child{flex:1 1 340px!important}
.st-key-split-charts [data-testid="stColumn"]{flex:1 1 380px!important}

/* cards = keyed Streamlit containers */
[class*="st-key-card-"]{background:var(--ciq-surface);border:1px solid var(--ciq-line);border-radius:var(--ciq-r);
  padding:18px 20px 14px;gap:.7rem;box-shadow:var(--ciq-shadow)}
.ciq-card-h{display:flex;align-items:baseline;justify-content:space-between;gap:12px}
.ciq-card-title{font-size:15px;font-weight:650;color:var(--ciq-ink);letter-spacing:-.01em}
.ciq-card-meta{font-size:12.5px;color:var(--ciq-ink-3);white-space:nowrap;overflow:hidden;text-overflow:ellipsis}
.ciq-card-meta b{color:var(--ciq-ink);font-weight:600}

/* chips */
.ciq-chips{display:flex;flex-wrap:wrap;gap:6px;align-items:center}
.ciq-chip{display:inline-flex;align-items:center;gap:6px;height:22px;padding:0 8px;border-radius:6px;background:var(--ciq-surface-2);
  border:1px solid var(--ciq-line);color:var(--ciq-ink-2);font-size:11.5px;font-weight:550;white-space:nowrap;line-height:1}
.ciq-chip i,.ciq-feed-name i,.ciq-ag-type i{width:7px;height:7px;border-radius:50%;flex:none;display:inline-block}

/* filing list */
.ciq-list{display:flex;flex-direction:column}
.ciq-row{border-top:1px solid var(--ciq-line)}
.ciq-row>summary{list-style:none;display:grid;grid-template-columns:58px minmax(0,1fr) auto 14px;align-items:center;gap:12px;
  padding:10px 8px;margin:0 -8px;border-radius:8px;cursor:pointer}
.ciq-row>summary::-webkit-details-marker{display:none}
.ciq-row>summary:hover{background:var(--ciq-surface-2)}
.ciq-row>summary:focus-visible{outline:2px solid var(--ciq-accent);outline-offset:-2px}
.ciq-time{display:flex;flex-direction:column;gap:3px;font:500 12px/1.2 var(--ciq-mono);color:var(--ciq-ink-2);font-variant-numeric:tabular-nums}
.ciq-time small{font:500 11px/1.2 var(--ciq-font);color:var(--ciq-ink-3)}
.ciq-main{min-width:0;display:flex;flex-direction:column;gap:2px}
.ciq-co{color:var(--ciq-ink);font-weight:600;font-size:13.5px;white-space:nowrap;overflow:hidden;text-overflow:ellipsis}
.ciq-subj{color:var(--ciq-ink-2);font-size:12.5px;white-space:nowrap;overflow:hidden;text-overflow:ellipsis}
.ciq-chev{display:flex;color:var(--ciq-ink-3);transition:transform .15s ease}
.ciq-row[open]>summary .ciq-chev{transform:rotate(90deg)}
.ciq-row[open]>summary{background:var(--ciq-surface-2)}
.ciq-row-body{padding:8px 0 14px 70px;font-size:13px;line-height:1.55;color:var(--ciq-ink-2)}
.ciq-row-body p{margin:0 0 10px;color:var(--ciq-ink)}
.ciq-facts{display:flex;flex-wrap:wrap;gap:6px 18px;font-size:12px;color:var(--ciq-ink-3)}
.ciq-facts b{color:var(--ciq-ink-2);font-weight:500;font-family:var(--ciq-mono);font-size:11.5px}
.ciq-row-foot{display:flex;justify-content:space-between;align-items:center;margin-top:10px}
.ciq-link{display:inline-flex;align-items:center;gap:6px;color:var(--ciq-accent-ink)!important;text-decoration:none!important;
  font-weight:550;font-size:12.5px}
.ciq-link .ciq-ico{width:13px;height:13px}
.ciq-link:hover{text-decoration:underline!important}
.ciq-dim{color:var(--ciq-ink-3);font-size:12px}
@media (max-width:640px){.ciq-row>summary{grid-template-columns:46px minmax(0,1fr) 14px}
  .ciq-row>summary .ciq-chip{display:none}.ciq-row-body{padding-left:0}}

/* agenda */
.ciq-ag-day{display:grid;grid-template-columns:48px minmax(0,1fr);gap:14px;padding:12px 0;border-top:1px solid var(--ciq-line)}
.ciq-date{display:flex;flex-direction:column;align-items:center;justify-content:center;height:54px;border-radius:10px;
  background:var(--ciq-surface);border:1px solid var(--ciq-line-2)}
.ciq-date .m{font-size:10px;font-weight:700;letter-spacing:.08em;text-transform:uppercase;color:var(--ciq-accent-ink);line-height:1.2}
.ciq-date .d{font-size:18px;font-weight:650;color:var(--ciq-ink);line-height:1.15}
.ciq-date .w{font-size:10px;color:var(--ciq-ink-3);line-height:1.3}
.ciq-date.ciq-past{background:var(--ciq-surface-2)}
.ciq-date.ciq-past .m{color:var(--ciq-ink-3)}
.ciq-ag-items{display:flex;flex-direction:column;gap:14px;min-width:0}
.ciq-ag-top{display:flex;justify-content:space-between;align-items:center;gap:8px}
.ciq-ag-type{display:inline-flex;align-items:center;gap:6px;font-size:11px;font-weight:650;letter-spacing:.06em;
  text-transform:uppercase;color:var(--ciq-ink-3)}
.ciq-ag-rel{font-size:12.5px;color:var(--ciq-accent-ink);font-weight:600;white-space:nowrap}
.ciq-ag-co{margin-top:4px;font-size:13.5px;font-weight:600;color:var(--ciq-ink)}
.ciq-ag-detail{margin-top:2px;font-size:12.5px;color:var(--ciq-ink-2);line-height:1.45;display:-webkit-box;-webkit-line-clamp:2;
  -webkit-box-orient:vertical;overflow:hidden}
.ciq-ag-chips{margin-top:8px}
.ciq-ag-note{margin-top:6px;font-size:12px;color:var(--ciq-ink-3)}

/* feed cards */
.ciq-feed-name{display:inline-flex;align-items:center;gap:8px;color:var(--ciq-ink);font-weight:600;min-width:0;white-space:nowrap;
  overflow:hidden;text-overflow:ellipsis;font-size:13.5px}
.ciq-feedgrid{display:grid;grid-template-columns:repeat(auto-fit,minmax(230px,1fr));gap:14px}
.ciq-fc{background:var(--ciq-surface);border:1px solid var(--ciq-line);border-radius:var(--ciq-r);padding:16px 18px 14px;
  box-shadow:var(--ciq-shadow)}
.ciq-fc-top{display:flex;justify-content:space-between;align-items:center;gap:8px}
.ciq-fc-num{margin:16px 0 14px;font-size:28px;font-weight:650;letter-spacing:-.02em;color:var(--ciq-ink);line-height:1;
  font-variant-numeric:tabular-nums}
.ciq-fc-num span{margin-left:8px;font-size:12.5px;font-weight:500;letter-spacing:0;color:var(--ciq-ink-3)}
.ciq-dl{display:grid;grid-template-columns:auto minmax(0,1fr);gap:7px 14px;margin:0;font-size:12.5px}
.ciq-dl dt{color:var(--ciq-ink-3)}
.ciq-dl dd{margin:0;color:var(--ciq-ink);text-align:right;font-variant-numeric:tabular-nums;white-space:nowrap;overflow:hidden;
  text-overflow:ellipsis}
.ciq-fc-note{margin-top:12px;padding-top:10px;border-top:1px solid var(--ciq-line);font-size:12px;color:var(--ciq-ink-2);line-height:1.45}

/* coverage strip: one square per day, darker = more collector runs */
.ciq-strip{display:grid;gap:4px}
.ciq-cell{height:30px;border-radius:4px;background:var(--ciq-surface-3);box-shadow:inset 0 0 0 1px var(--ciq-line)}
.ciq-cell.l1{background:var(--ciq-ramp-1)}.ciq-cell.l2{background:var(--ciq-ramp-2)}.ciq-cell.l3{background:var(--ciq-ramp-3)}
.ciq-cell.l4{background:var(--ciq-ramp-4)}
.ciq-cell.l1,.ciq-cell.l2,.ciq-cell.l3,.ciq-cell.l4{box-shadow:none}
.ciq-cell.ciq-today{outline:1.5px solid var(--ciq-ink-2);outline-offset:1px}
.ciq-axis{display:flex;justify-content:space-between;align-items:center;margin-top:10px;font-size:12px;color:var(--ciq-ink-3)}
.ciq-legend{display:inline-flex;align-items:center;gap:4px}
.ciq-legend .ciq-cell{width:11px;height:11px;border-radius:3px;display:inline-block;outline:0}

/* callouts, empty states, detail */
.ciq-callout{display:flex;gap:10px;align-items:flex-start;padding:11px 14px;border-radius:10px;border:1px solid var(--ciq-line);
  background:var(--ciq-surface-2);font-size:13px;line-height:1.5;color:var(--ciq-ink-2)}
.ciq-callout.ciq-info{background:var(--ciq-info-bg);border-color:var(--ciq-info-line)}
.ciq-callout.ciq-warn{background:var(--ciq-warn-bg);border-color:var(--ciq-warn-line)}
.ciq-callout>.ciq-ico{margin-top:3px}
.ciq-callout b{color:var(--ciq-ink);font-weight:600}
.ciq-empty{display:flex;gap:10px;align-items:center;padding:16px 2px;color:var(--ciq-ink-3);font-size:13px}
.ciq-detail{display:flex;flex-direction:column;gap:14px}
.ciq-d-head{display:flex;justify-content:space-between;align-items:center;gap:12px}
.ciq-d-id{font:500 12px var(--ciq-mono);color:var(--ciq-ink-3)}
.ciq-quote{margin:0;padding:14px 16px;border-radius:10px;background:var(--ciq-surface-2);border:1px solid var(--ciq-line);
  color:var(--ciq-ink);font-size:13.5px;line-height:1.6;white-space:pre-wrap;word-break:break-word}
.ciq-grid2{display:grid;grid-template-columns:repeat(2,minmax(0,1fr));gap:10px}
@media (max-width:720px){.ciq-grid2{grid-template-columns:1fr}}
.ciq-fact{padding:12px 14px;border-radius:10px;border:1px solid var(--ciq-line);background:var(--ciq-surface-2)}
.ciq-fact-k{font-size:11px;font-weight:650;letter-spacing:.06em;text-transform:uppercase;color:var(--ciq-ink-3)}
.ciq-fact-v{margin-top:6px;font-size:13.5px;color:var(--ciq-ink);font-weight:550}
.ciq-fact-v code{font-family:var(--ciq-mono);font-size:12.5px;background:none;color:var(--ciq-ink);padding:0}
.ciq-fact-n{margin-top:6px;font-size:12px;color:var(--ciq-ink-2);line-height:1.45}
.ciq-section{font-size:11px;font-weight:650;letter-spacing:.07em;text-transform:uppercase;color:var(--ciq-ink-3);margin:6px 0 -4px}
.ciq-table{width:100%;border-collapse:collapse;font-size:12.5px}
.ciq-table th{font-weight:550;color:var(--ciq-ink-3);text-align:left;padding:7px 10px 7px 0;border-bottom:1px solid var(--ciq-line)}
.ciq-table td{color:var(--ciq-ink-2);padding:8px 10px 8px 0;border-bottom:1px solid var(--ciq-line);vertical-align:top}
.ciq-table td.mono{font-family:var(--ciq-mono);font-size:12px;color:var(--ciq-ink)}
.ciq-table tr:last-child td{border-bottom:0}

/* corporate actions */
[class*="st-key-carow-"]{border-top:1px solid var(--ciq-line);padding-top:12px}
.ciq-ca{display:grid;grid-template-columns:48px minmax(0,1fr) auto;gap:14px;align-items:start}
.ciq-ca-top{display:flex;flex-wrap:wrap;align-items:center;gap:8px}
.ciq-ca-purpose{margin-top:6px;font-size:12px;letter-spacing:.02em;color:var(--ciq-ink-2);line-height:1.5}
.ciq-ca-meta{margin-top:5px;font-size:12px;color:var(--ciq-ink-3)}
.ciq-ca-when{font-size:12.5px;font-weight:600;color:var(--ciq-ink-3);white-space:nowrap;text-align:right;padding-top:2px}
.ciq-ca-when.ciq-soon{color:var(--ciq-accent-ink)}
[class*="st-key-ca-open-"] button{color:var(--ciq-accent-ink);font-weight:550}
[class*="st-key-ca-open-"] button:hover{color:var(--ciq-accent-deep)}

/* Streamlit widgets tuned to the palette */
[data-testid="stExpander"] details{border-color:var(--ciq-line)!important;border-radius:12px!important}
[data-testid="stDataFrame"]{border-radius:12px}
div[role="dialog"]{border:1px solid var(--ciq-line)!important;border-radius:16px!important;
  box-shadow:0 24px 60px -12px rgba(15,27,45,.28)!important}
.ciq-foot{margin-top:28px;padding-top:16px;border-top:1px solid var(--ciq-line-2);font-size:12px;color:var(--ciq-ink-3)}
.ciq-count{font-size:13px;color:var(--ciq-ink-2)}.ciq-count b{color:var(--ciq-ink);font-weight:650}
.ciq-p{margin:0;font-size:13px;line-height:1.55;color:var(--ciq-ink-2)}

/* ---- 2026-12 refresh: hero headers, accent-barred tiles, softer cards, tile-style rows ---- */
.ciq-ph{position:relative;overflow:hidden;padding:30px 34px 28px;margin-bottom:6px;border-radius:22px;color:#fff;
  background:linear-gradient(120deg,#0F1B2D 0%,#173A73 55%,#257DE0 120%);box-shadow:0 16px 36px rgba(23,58,115,.22)}
.ciq-ph::after{content:"";position:absolute;right:-70px;top:-80px;width:280px;height:280px;border-radius:50%;background:rgba(255,255,255,.08)}
.ciq-ph::before{content:"";position:absolute;right:110px;bottom:-120px;width:220px;height:220px;border-radius:50%;background:rgba(255,255,255,.06)}
.ciq-ph>*{position:relative;z-index:1}
.ciq-eyebrow{color:#9DC8F7;margin-bottom:10px}
.ciq-title{color:#fff;font-size:34px;font-weight:800;letter-spacing:-.03em}
.ciq-sub{color:#DCE9FA;max-width:700px}
.ciq-kpis .ciq-stat{position:relative;overflow:hidden;border-radius:18px;padding:18px 20px 16px 24px;transition:transform .15s,box-shadow .15s}
.ciq-kpis .ciq-stat:hover{transform:translateY(-2px);box-shadow:0 14px 28px rgba(15,27,45,.12)}
.ciq-kpis .ciq-stat::before{content:"";position:absolute;left:0;top:0;bottom:0;width:6px;background:#257DE0}
.ciq-kpis .ciq-stat:nth-child(2)::before{background:#F47230}.ciq-kpis .ciq-stat:nth-child(3)::before{background:#00B894}
.ciq-kpis .ciq-stat:nth-child(4)::before{background:#F2A600}
.ciq-kpis .ciq-stat-label{font-size:12px;font-weight:700;letter-spacing:.06em;text-transform:uppercase;color:var(--ciq-ink-3)}
.ciq-kpis .ciq-stat-value{font-size:34px;font-weight:800;letter-spacing:-.03em}
[class*="st-key-card-"]{border-radius:20px;padding:22px 24px 18px;box-shadow:0 10px 28px rgba(15,27,45,.07)}
.ciq-card-title{font-size:17px;font-weight:750;letter-spacing:-.02em}
.ciq-row>summary{border-radius:12px;padding:12px 10px}
.ciq-ag-day{border-top:0;margin-top:10px;padding:12px 14px;border-radius:14px;background:var(--ciq-surface-2)}
.ciq-ag-day .ciq-date{background:#fff}
.ciq-fc{border-radius:18px;border-top:5px solid var(--ciq-line-2);transition:transform .15s,box-shadow .15s}
.ciq-fc:hover{transform:translateY(-2px);box-shadow:0 14px 28px rgba(15,27,45,.12)}
.ciq-fc.ciq-fc-good{border-top-color:var(--ciq-good)}.ciq-fc.ciq-fc-warn{border-top-color:var(--ciq-warn)}
.ciq-fc.ciq-fc-critical{border-top-color:var(--ciq-critical)}
.ciq-fc-num{font-size:32px;font-weight:800}
[class*="st-key-carow-"]{border-top:0;padding-top:0;margin-top:8px}
.ciq-ca{padding:14px 16px;border-radius:14px;background:var(--ciq-surface-2);border-left:5px solid var(--ciq-line-2);
  grid-template-columns:48px minmax(0,1fr) auto}
.ciq-ca .ciq-date{background:#fff}
.ciq-ca-when.ciq-soon{background:var(--ciq-info-bg);padding:3px 10px;border-radius:99px}
.ciq-chip{border-radius:99px;height:24px;padding:0 10px}
.ciq-table th{font-size:11px;text-transform:uppercase;letter-spacing:.06em}
[data-testid="stDataFrame"]{border:1px solid var(--ciq-line);border-radius:14px;overflow:hidden}
.ciq-count{display:inline-block;padding:5px 12px;border-radius:99px;background:var(--ciq-surface-2);border:1px solid var(--ciq-line)}
.st-key-card-filings{border-top:5px solid #257DE0}
.ciq-agenda{max-height:700px;overflow-y:auto;padding-right:6px;margin-right:-6px;scrollbar-width:thin}
.ciq-agenda::-webkit-scrollbar{width:6px}.ciq-agenda::-webkit-scrollbar-thumb{background:var(--ciq-line-2);border-radius:99px}
"""
