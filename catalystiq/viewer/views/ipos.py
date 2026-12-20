"""IPOs: facts read from NSE's official IPO feeds and offer documents, each with its page and quote.

Read-only, and facts only: no ratings, rankings or recommendations. The IPO database is a separate
file; this is the one page that reads it, and only through `catalystiq.ipo.readonly`.
"""
from contextlib import contextmanager
from datetime import date

import pandas as pd
import streamlit as st

from catalystiq.ipo import readonly as R
from catalystiq.viewer import queries as Q
from catalystiq.viewer import ui

NOT_USED = "Sources disagree: not used"
STALE_NOTE = "NSE has not rebuilt this feed since the last check. Normal outside working hours."
DAY = "%d-%b-%Y"


@contextmanager
def ipo_database():
    """Read-only connection to the IPO database; shows a helpful screen instead of an error trace."""
    try:
        conn = R.open_readonly()
    except R.IpoUnavailable as exc:
        st.html(THEME)
        ui.header("IPOs", "Facts read from NSE's official IPO feeds and offer documents, each with its page and "
                  "quote. No ratings or recommendations.")
        st.html(ui.callout("warn", f"<b>The IPO database cannot be shown.</b> {ui.esc(exc)}"))
        if exc.command:
            st.code(exc.command, language="bash")
        st.stop()
    try:
        yield conn
    finally:
        conn.close()


def day(d: date | None) -> str:
    return d.strftime(DAY) if d else "no date"


GRADIENTS = ("linear-gradient(135deg,#0EA5A4,#0B7C80)", "linear-gradient(135deg,#38BDF8,#2563EB)",
             "linear-gradient(135deg,#34D399,#059669)", "linear-gradient(135deg,#818CF8,#4F46E5)",
             "linear-gradient(135deg,#22D3EE,#0891B2)", "linear-gradient(135deg,#60A5FA,#1D4ED8)")
CHECKS = {"pass": ("good", "✓ all pass"), "differs": ("bad", "⚠ differs"), "none": ("none", "—")}


def fact_tile_html(row: dict) -> str:
    """One detail as a tile: label, value, source. Click it to read the exact quotation(s) and page."""
    state = row["state"]
    if state == "none":
        return (f'<div class="ipo-tile none"><div class="k">{ui.esc(row["label"])}</div>'
                '<div class="v">not found</div></div>')
    if state == "unchecked":
        return (f'<div class="ipo-tile none"><div class="k">{ui.esc(row["label"])}</div>'
                '<div class="v">found, but its quote did not pass the page check (not used)</div></div>')
    if state == "conflict":
        value = ui.status("critical", NOT_USED)
        source = "".join(f'<div class="c">{ui.esc(c["label"])}: <b>{ui.esc(c["value"])}</b> '
                         f'<span>({ui.esc(c["sources"])})</span></div>' for c in row["conflicts"])
    else:
        note = f' <small>({ui.esc(row["missing"])}: not found)</small>' if row["missing"] else ""
        value = f'{ui.esc(row["value"])}{note}'
        source = f'<span class="src">{ui.esc(row["sources"])}</span>'
    quotes = "".join(
        f'<div class="qh">{ui.esc(q["source"])} · {ui.esc(q["rules"])}'
        f'{" · NOT CHECKED: " + ui.esc(q["unchecked"]) if q["unchecked"] else ""}</div>'
        f'<p class="ciq-quote">{ui.esc(q["quote"])}</p>' for q in row["quotes"])
    tail = '<div class="more">exact words ›</div>' if quotes else ""
    inner = (f'<summary><div class="k">{ui.esc(row["label"])}</div><div class="v">{value}</div>'
             f'<div class="s">{source}</div>{tail}</summary><div class="q">{quotes}</div>')
    return f'<details class="ipo-tile {"bad" if state == "conflict" else ""}">{inner}</details>'


def issue_card_html(i: dict, selected: bool) -> str:
    known = i["documents_known"]
    pct = round(100 * i["documents_downloaded"] / known) if known else 0
    kind, text = CHECKS[i["checks"]]
    board = i["board"] if i["board"] != "unknown" else "board not yet known"
    return (f'<div class="ipo-card{" sel" if selected else ""}">'
            f'<div class="top"><div class="av" style="background:{GRADIENTS[i["id"] % len(GRADIENTS)]}">'
            f'{ui.esc((i["company"] or "?")[:1].upper())}</div><div class="who"><div class="name">{ui.esc(i["company"])}</div>'
            f'<div class="sub">{ui.esc(board)} · issue #{i["id"]}</div></div></div>'
            f'<div class="last">{ui.esc(i["latest_event"])} <span>· {ui.esc(day(i["last_date"]))}</span></div>'
            f'<div class="bar"><i style="width:{pct}%"></i></div>'
            f'<div class="stats"><span>Documents <b>{i["documents_downloaded"]} of {known}</b></span>'
            f'<span>Facts <b>{i["facts"]}</b></span><span class="chk {kind}">{ui.esc(text)}</span></div></div>')


def feed_cards_html(health: dict, now) -> str:
    cards = []
    for f in health["feeds"]:
        good = ui.ago(f["last_good"], now) if f["last_good"] else "never"
        cards.append(f'<div class="ipo-feed {f["level"]}"><div class="top"><b>{ui.esc(f["label"])}</b>'
                     f'{ui.status(f["level"], f["verdict"].capitalize())}</div>'
                     f'<div class="row"><span>Last good fetch</span><b>{ui.esc(good)}</b></div>'
                     f'<div class="row"><span>Failures in a row</span><b>{f["failures_in_a_row"]}</b></div></div>')
    return '<div class="ipo-feeds">' + "".join(cards) + "</div>"


def upcoming_agenda(data: dict) -> str:
    events = []
    for item in data["dates"]:
        detail = " · ".join(x for x in (item["price_band"] and f"price band {item['price_band']}",
                                        item["lot"] and f"lot {item['lot']} shares") if x)
        if item["open_now"]:
            events.append({"date": data["today"], "type": "Bidding open today", "company": item["company"],
                           "detail": detail, "kinds": []})
        for d in item["dates"]:
            if data["today"] <= d["date"] <= data["end"]:
                events.append({"date": d["date"], "type": d["label"], "company": item["company"],
                               "detail": detail, "kinds": []})
    events.sort(key=lambda e: e["date"])
    return ui.agenda(events, data["today"])


# The IPO section has its own look (a light, cool page with a sunrise-coloured header, rounded cards, company
# avatars and tiles) so it is never mistaken for the stock pages. It is injected by this page only, so it goes
# away when you leave it, and it re-points the viewer's colour tokens so shared components follow.
THEME = """<style>
:root{--ciq-bg:#F3F5FA;--ciq-surface:#fff;--ciq-surface-2:#F6F8FD;--ciq-surface-3:#EBEFF8;--ciq-line:#E3E8F3;
  --ciq-line-2:#CFD7EA;--ciq-ink:#111827;--ciq-ink-2:#374159;--ciq-ink-3:#6B7592;--ciq-accent:#2563EB;
  --ciq-accent-ink:#1553B8;--ciq-accent-deep:#0F3F8F;--ciq-info-bg:#EEF5FF;--ciq-info-line:#C9DDFB;
  --ciq-shadow:0 10px 30px rgba(31,41,90,.08)}
.stApp,[data-testid="stAppViewContainer"],[data-testid="stMain"],[data-testid="stHeader"]{background:#F3F5FA!important}
.ciq-ph{position:relative;overflow:hidden;padding:34px 36px 30px;margin-bottom:8px;border-radius:24px;color:#fff;
  background:linear-gradient(120deg,#0B5F63 0%,#0EA5A4 48%,#2563EB 115%);box-shadow:0 18px 40px rgba(14,120,160,.30)}
.ciq-ph::after{content:"";position:absolute;right:-60px;top:-70px;width:280px;height:280px;border-radius:50%;
  background:rgba(255,255,255,.16)}
.ciq-ph::before{content:"";position:absolute;right:120px;bottom:-110px;width:220px;height:220px;border-radius:50%;
  background:rgba(255,255,255,.1)}
.ciq-ph .ciq-title{color:#fff;font-size:40px;font-weight:800;letter-spacing:-.03em;position:relative;z-index:1}
.ciq-ph .ciq-sub{color:#fff;opacity:.95;max-width:680px;font-size:15px;position:relative;z-index:1}
.ciq-kpis .ciq-stat{background:#fff;border:0;border-radius:20px;box-shadow:0 10px 30px rgba(31,41,90,.08);position:relative;overflow:hidden}
.ciq-kpis .ciq-stat::before{content:"";position:absolute;left:0;top:0;bottom:0;width:6px;background:linear-gradient(#0EA5A4,#0B7C80)}
.ciq-kpis .ciq-stat:nth-child(2)::before{background:linear-gradient(#38BDF8,#2563EB)}
.ciq-kpis .ciq-stat:nth-child(3)::before{background:linear-gradient(#34D399,#059669)}
.ciq-kpis .ciq-stat:nth-child(4)::before{background:linear-gradient(#818CF8,#4F46E5)}
.ciq-kpis .ciq-stat-label{color:#6B7592;font-weight:600}
.ciq-kpis .ciq-stat-value{font-weight:800;letter-spacing:-.03em}
[class*="st-key-card-ipo-"]{background:#fff;border:0;border-radius:22px;padding:24px 26px 20px;
  box-shadow:0 10px 30px rgba(31,41,90,.08)}
[class*="st-key-card-ipo-"] .ciq-card-title{font-size:19px;font-weight:800;letter-spacing:-.02em;color:#111827}
[class*="st-key-card-ipo-"] .ciq-table th{background:#F3F5FA;color:#6B7592;font-size:11px;text-transform:uppercase;
  letter-spacing:.07em;border:0;padding:10px}
[class*="st-key-card-ipo-"] .ciq-table td{padding:12px 10px}
[class*="st-key-card-ipo-"] .ciq-status{background:#F3F5FA;border-radius:999px;padding:3px 11px 3px 8px}
.ciq-callout{border-radius:14px}
.ciq-quote{background:#F3F8FF;border:0;border-left:4px solid #2563EB;border-radius:4px 14px 14px 4px;color:#111827}
.ciq-link{color:#1553B8}
[data-testid="stSelectbox"] [data-baseweb="select"]>div{background:#fff;border:1.5px solid #E3E8F3;border-radius:14px}
[data-testid="stDataFrame"]{border-radius:14px;overflow:hidden;border:1px solid #E3E8F3}
[class*="st-key-nav"][class*="-ipos"]{background:rgba(37,99,235,.30);border-radius:12px}
/* feed cards */
.ipo-feeds{display:grid;grid-template-columns:repeat(auto-fit,minmax(260px,1fr));gap:14px}
.ipo-feed{border-radius:18px;padding:16px 18px;background:#F6F8FD;border:1px solid #E3E8F3;border-left:6px solid #18C5A8}
.ipo-feed.warn{border-left-color:#FFB020;background:#FFF9EC}.ipo-feed.critical{border-left-color:#F0436A;background:#FFF2F5}
.ipo-feed .top{display:flex;justify-content:space-between;align-items:center;margin-bottom:10px;font-size:15px}
.ipo-feed .row{display:flex;justify-content:space-between;font-size:13px;color:#6B7592;padding:3px 0}
.ipo-feed .row b{color:#111827}
.ipo-days{display:flex;flex-wrap:wrap;gap:8px;margin-top:6px}
.ipo-days span{font-size:12px;font-weight:600;padding:4px 10px;border-radius:999px;background:#E8FAF5;color:#08785F}
.ipo-days span.miss{background:#FFE9EE;color:#C2264E}
/* IPO cards */
.ipo-grid{display:grid;grid-template-columns:repeat(auto-fill,minmax(250px,1fr));gap:14px;margin-bottom:6px}
.ipo-card{border-radius:18px;padding:16px;background:#fff;border:1.5px solid #E3E8F3;transition:.15s}
.ipo-card:hover{transform:translateY(-2px);box-shadow:0 12px 26px rgba(31,41,90,.12)}
.ipo-card.sel{border-color:#2563EB;box-shadow:0 0 0 4px rgba(37,99,235,.14)}
.ipo-card .top{display:flex;gap:12px;align-items:center}
.ipo-card .av{width:42px;height:42px;border-radius:14px;color:#fff;font-weight:800;font-size:19px;display:flex;
  align-items:center;justify-content:center;flex:none}
.ipo-card .name{font-weight:750;font-size:14.5px;color:#111827;line-height:1.25}
.ipo-card .sub{font-size:12px;color:#6B7592;margin-top:2px}
.ipo-card .last{margin:12px 0 10px;font-size:12.5px;color:#374159}.ipo-card .last span{color:#6B7592}
.ipo-card .bar{height:6px;border-radius:99px;background:#E9EDF7;overflow:hidden}
.ipo-card .bar i{display:block;height:100%;border-radius:99px;background:linear-gradient(90deg,#18C5A8,#0A8F9E)}
.ipo-card .stats{display:flex;flex-wrap:wrap;gap:6px 14px;margin-top:10px;font-size:12px;color:#6B7592;align-items:center}
.ipo-card .stats b{color:#111827}
.ipo-card .chk{margin-left:auto;font-weight:700;padding:2px 9px;border-radius:99px;background:#F0F2F8;color:#6B7592}
.ipo-card .chk.good{background:#E3F8F0;color:#08785F}.ipo-card .chk.bad{background:#FFE6EC;color:#C2264E}
/* fact tiles */
.ipo-tiles{display:grid;grid-template-columns:repeat(auto-fill,minmax(210px,1fr));gap:12px}
.ipo-tile{background:#F6F8FD;border:1px solid #E3E8F3;border-radius:16px;padding:14px 16px}
.ipo-tile>summary{list-style:none;cursor:pointer}.ipo-tile>summary::-webkit-details-marker{display:none}
.ipo-tile .k{font-size:11px;font-weight:700;letter-spacing:.07em;text-transform:uppercase;color:#6B7592}
.ipo-tile .v{margin-top:6px;font-size:18px;font-weight:800;letter-spacing:-.02em;color:#111827;line-height:1.25}
.ipo-tile .v small{font-size:11px;font-weight:500;color:#6B7592;letter-spacing:0}
.ipo-tile .s{margin-top:8px}.ipo-tile .src{display:inline-block;font-size:11.5px;font-weight:600;padding:2px 9px;
  border-radius:99px;background:#fff;border:1px solid #E3E8F3;color:#374159}
.ipo-tile .more{margin-top:8px;font-size:11.5px;font-weight:700;color:#1553B8}
.ipo-tile .c{font-size:12.5px;margin-top:6px;color:#374159}.ipo-tile .c span{color:#6B7592}
.ipo-tile.none{background:#fff;border-style:dashed}.ipo-tile.none .v{font-size:13px;font-weight:500;color:#9AA3BD}
.ipo-tile.bad{background:#FFF2F5;border-color:#FAC9D5}
.ipo-tile[open]{grid-column:1/-1;background:#fff;box-shadow:0 8px 22px rgba(31,41,90,.10)}
.ipo-tile .q{margin-top:10px}.ipo-tile .qh{font-size:12px;color:#6B7592;margin:8px 0 4px}
/* checks, timeline, documents */
.ipo-checks{display:flex;flex-direction:column;gap:8px}
.ipo-check{display:flex;gap:12px;align-items:center;padding:10px 14px;border-radius:14px;background:#F6F8FD;font-size:13.5px;color:#111827}
.ipo-tl{position:relative;margin-left:8px;padding-left:22px;border-left:2px solid #E3E8F3}
.ipo-tl .i{position:relative;padding:6px 0 16px;font-size:13.5px;color:#111827}
.ipo-tl .i::before{content:"";position:absolute;left:-30px;top:10px;width:14px;height:14px;border-radius:50%;
  background:linear-gradient(135deg,#0EA5A4,#2563EB);box-shadow:0 0 0 4px #fff}
.ipo-tl .d{font-size:12px;font-weight:700;color:#1553B8;margin-bottom:2px}
.ipo-docs{display:flex;flex-direction:column;gap:10px}
.ipo-doc{display:flex;flex-wrap:wrap;gap:6px 14px;align-items:center;padding:12px 16px;border-radius:14px;background:#F6F8FD;font-size:13px;color:#374159}
.ipo-doc .id{font-weight:800;color:#111827}.ipo-doc .kind{font-weight:700;color:#111827;min-width:150px}
.ipo-doc .chip{font-size:11.5px;font-weight:700;padding:2px 10px;border-radius:99px;background:#E3F8F0;color:#08785F}
.ipo-doc .chip.no{background:#EEF0F7;color:#6B7592}
.ipo-strip{display:flex;flex-wrap:wrap;gap:8px;margin:0 0 14px}
.ipo-title{display:flex;flex-wrap:wrap;gap:10px;align-items:center;margin:8px 0 2px}
.ipo-title .n{font-size:26px;font-weight:800;letter-spacing:-.03em;color:#111827}
.ipo-title .b{font-size:12px;font-weight:700;padding:3px 11px;border-radius:99px;background:#fff;border:1px solid #E3E8F3;color:#374159}
</style>"""


now = Q.now_ist()
with ipo_database() as conn:
    ov = R.overview(conn, now)
    health = R.feed_health(conn, now)
    ahead = R.upcoming(conn, now, days=14)
    issue_list = R.issues(conn, now)
    latest = R.latest_events(conn, now.date(), days=14)

    st.html(THEME)
    ui.header("IPOs", "Facts read from NSE's official IPO feeds and offer documents, each with its page and quote. "
              "No ratings or recommendations.")
    overall = {"good": "All feeds healthy", "warn": "Feeds need a look", "critical": "A feed is failing"}[health["level"]]
    st.html('<div class="ipo-strip">' + ui.status(health["level"], overall)
            + ui.chip(f"{ov['documents_downloaded']} of {ov['documents_known']} documents downloaded")
            + ui.chip(f"{ov['facts']} checked facts") + "</div>")
    st.html(ui.kpis([
        ("IPOs tracked", f"{ov['issues']:,}", f"{ov['companies']:,} companies"),
        ("Events", f"{ov['events']:,}", "filings and notices"),
        ("Documents downloaded", f"{ov['documents_downloaded']:,} of {ov['documents_known']:,}", "downloaded on request"),
        ("Checked facts", f"{ov['facts']:,}", f"across {ov['issues_with_facts']:,} IPOs"),
    ]))

    # ---- feed health
    with st.container(key="card-ipo-health"):
        st.html(ui.card_header("Feed health", "NSE's Offer documents and Circulars feeds"))
        st.html(feed_cards_html(health, now))
        if any(f["last_attempt_status"] == "stale" for f in health["feeds"]):
            st.html(f'<p class="ciq-p"><b>Delayed</b> (stale): {ui.esc(STALE_NOTE)}</p>')
        for f in [f for f in health["feeds"] if f["paused_until"]]:
            st.html(ui.callout("warn", f"<b>{ui.esc(f['label'])} is paused</b> until {ui.esc(ui.full_when(f['paused_until']))}."))
        caps = health["pre_midnight"]
        if caps:
            days = "".join(f'<span class="{"" if c["captured"] else "miss"}">{c["day"]:%d-%b} '
                           f'{"captured" if c["captured"] else "MISSED"}</span>' for c in caps)
            st.html('<p class="ciq-p" style="margin-top:12px">Pre-midnight Circulars capture (a good fetch 23:30-23:59 IST)'
                    f'</p><div class="ipo-days">{days}</div>')
        else:
            st.html('<p class="ciq-p" style="margin-top:12px">Pre-midnight Circulars capture: no completed day to check yet.</p>')

    # ---- upcoming dates
    with st.container(key="card-ipo-upcoming"):
        st.html(ui.card_header("Upcoming dates", "Next 14 days · from checked document details only"))
        if ahead["dates"]:
            st.html(upcoming_agenda(ahead))
        else:
            st.html(ui.empty("No IPO dates in the next 14 days from checked document details. Dates appear here "
                             "once an IPO's documents are downloaded and read."))
        for d in ahead["disagreeing"]:
            st.html(ui.callout("warn", f"<b>{ui.esc(d['company'])}</b> (#{d['issue_id']}): documents disagree on a "
                                       f"date, so none of its dates are shown."))
        if ahead["not_shown"]:
            st.html(f'<p class="ciq-p">Not shown: {ahead["not_shown"]} IPO(s) with no details read from a stored '
                    "document. Dates in feed items are not used here.</p>")

    # ---- IPO list and selection
    with st.container(key="card-ipo-list"):
        st.html(ui.card_header("IPOs", f"<b>{len(issue_list)}</b> · most recent first"))
        if not issue_list:
            st.html(ui.empty("No IPOs recorded yet. They appear once the IPO watcher has seen NSE's feeds."))
        else:
            by_id = {i["id"]: i for i in issue_list}
            default = next((n for n, i in enumerate(issue_list) if i["facts"]), 0)
            chosen = st.selectbox("IPO", [i["id"] for i in issue_list], index=default,
                                  format_func=lambda n: f"{by_id[n]['company']} (#{n})")
            st.html('<div class="ipo-grid">' + "".join(issue_card_html(i, i["id"] == chosen) for i in issue_list) + "</div>")

    if issue_list:
        sel = by_id[chosen]
        detail = R.facts(conn, chosen, now)
        timeline = R.timeline(conn, chosen)
        docs = R.documents(conn, chosen)
        snaps = R.snapshots(conn, chosen, now)
        board = sel["board"] if sel["board"] != "unknown" else "board not yet known"
        st.html(f'<div class="ipo-title"><span class="n">{ui.esc(sel["company"])}</span>'
                f'<span class="b">{ui.esc(board)}</span><span class="b">issue #{sel["id"]}</span>'
                + (f'<span class="b">{ui.esc(sel["isin"])}</span>' if sel["isin"] else "") + "</div>")

        with st.container(key="card-ipo-facts"):
            st.html(ui.card_header("Facts from documents", "Click a tile to read the exact words and page"))
            if detail["has_facts"]:
                st.html('<div class="ipo-tiles">' + "".join(fact_tile_html(r) for r in detail["rows"]) + "</div>")
            else:
                st.html(ui.empty("\n".join(detail["why_none"][:1])))
                st.html('<div class="ciq-p">' + "<br>".join(ui.esc(t) for t in detail["why_none"][1:]) + "</div>")

        with st.container(key="card-ipo-checks"):
            st.html(ui.card_header("Arithmetic checks", "Plain sums and comparisons of the stated figures; nothing is changed"))
            if detail["checks"]:
                st.html('<div class="ipo-checks">' + "".join(
                    f'<div class="ipo-check">{ui.status("good" if c["ok"] else "critical", c["word"])}'
                    f'<span>{ui.esc(c["text"])}</span></div>' for c in detail["checks"]) + "</div>")
            else:
                st.html(ui.empty("No checks could be run: the figures they need have not been read from a document."))

        with st.container(key="card-ipo-timeline"):
            st.html(ui.card_header("Timeline", "Oldest first · from NSE's feeds"))
            if timeline:
                items = []
                for e in timeline:
                    url = ui.safe_url(e["link"])
                    link = (f' <a class="ciq-link" href="{ui.esc(url)}" target="_blank" rel="noopener noreferrer">'
                            f'{ui.esc(e["document"])} {ui.icon("external")}</a>' if url else "")
                    items.append(f'<div class="i"><div class="d">{ui.esc(day(e["date"]))}</div>'
                                 f'{ui.esc(e["label"].capitalize())}{link}</div>')
                st.html('<div class="ipo-tl">' + "".join(items) + "</div>")
            else:
                st.html(ui.empty("No events recorded for this IPO yet."))

        with st.container(key="card-ipo-documents"):
            st.html(ui.card_header("Documents", f"<b>{sum(d['downloaded'] for d in docs)}</b> of {len(docs)} downloaded"))
            if docs:
                st.html('<div class="ipo-docs">' + "".join(
                    f'<div class="ipo-doc"><span class="id">#{d["id"]}</span><span class="kind">{ui.esc(d["kind"])}</span>'
                    f'<span>{ui.esc(day(d["filed"]) if d["filed"] else "")}</span>'
                    + (f'<span class="chip">Downloaded</span><span>{ui.esc(d["state"])}</span>' if d["downloaded"] else
                       '<span class="chip no">Not downloaded</span>'
                       '<span>needs the owner’s approval to download</span>')
                    + "</div>" for d in docs) + "</div>")
            else:
                st.html(ui.empty("No documents registered for this IPO yet."))

        if snaps:                                   # nothing at all until a snapshot exists
            with st.container(key="card-ipo-subscription"):
                st.html(ui.card_header("Subscription", f"<b>{len(snaps)}</b> snapshot(s) recorded by the owner"))
                for s in snaps:
                    st.html(f'<p class="ciq-p"><b>As of {ui.esc(s["as_of"])}</b>{" · final" if s["final"] else ""} · '
                            f'recorded {ui.esc(s["captured_at"])} · source: {ui.esc(s["source"])}</p>')
                    st.dataframe(pd.DataFrame({
                        "Category": [r["category"] for r in s["rows"]],
                        "Times subscribed": [r["times_subscribed"] for r in s["rows"]],
                        "Shares offered": [r["shares_offered"] for r in s["rows"]],
                        "Shares bid": [r["shares_bid"] for r in s["rows"]],
                        "Applications": [r["applications"] for r in s["rows"]]}),
                        hide_index=True, width="stretch")

    # ---- latest events, all IPOs
    with st.container(key="card-ipo-events"):
        st.html(ui.card_header("Latest events", "All IPOs · last 14 days · newest first"))
        if latest:
            st.dataframe(pd.DataFrame({
                "Date": [day(e["date"]) for e in latest], "Event": [e["label"] for e in latest],
                "Company": [e["company"] for e in latest], "Board": [e["board"] for e in latest],
                "Issue": [f"#{e['issue_id']}" if e["issue_id"] else "pipeline" for e in latest],
                "Document": [e["document"] for e in latest]}), hide_index=True, width="stretch")
        else:
            st.html(ui.empty("No IPO events dated in the last 14 days."))

ui.footer()
