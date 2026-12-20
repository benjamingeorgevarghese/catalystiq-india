"""Filings: every announcement collected, searchable, with the full record one click away."""
from datetime import timedelta

import pandas as pd
import streamlit as st

from catalystiq.viewer import ui
from catalystiq.viewer import queries as Q

LIMIT = 1000
now = Q.now_ist()
WINDOWS = {"Today": Q.start_of_day(now), "7 days": now - timedelta(days=7),
           "30 days": now - timedelta(days=30), "All time": None}

with ui.database() as conn:
    ui.header("Filings", "Every filing collected from NSE, newest first: announcements, board meetings, results and "
              "corporate actions. Search or filter, then click a row to read the filing in full.")
    card = st.container(key="card-filings")
    card.html(ui.card_header("Find a filing", "Search, narrow by time, subject or feed, then click a row"))
    c1, c2, c3 = card.columns([2.6, 1.7, 1.5], vertical_alignment="center")
    search = c1.text_input("Search", placeholder="Search company or text", icon=":material/search:",
                           label_visibility="collapsed", key="f-search")
    window = c2.segmented_control("Published", list(WINDOWS), default="All time", label_visibility="collapsed",
                                  key="f-window") or "All time"
    subject = c3.selectbox("Subject", ["All subjects", *Q.categories(conn)], label_visibility="collapsed",
                           key="f-subject")
    c4, c5 = card.columns([4, 1.3], vertical_alignment="center")
    chosen = c4.pills("Feeds", sorted(Q.feeds(conn), key=ui.feed_rank), selection_mode="multi", format_func=ui.feed_label,
                      label_visibility="collapsed", key="f-feeds")
    hide = c5.toggle("Hide fund NAV notices", value=True, key="f-hide")

    filters = dict(feeds=chosen or None, search=search.strip() or None,
                   category=None if subject == "All subjects" else subject, since=WINDOWS[window])
    rows = Q.announcements(conn, hide_routine=hide, limit=LIMIT, **filters)
    hidden = (Q.count_announcements(conn, **filters) - Q.count_announcements(conn, hide_routine=True, **filters)
              if hide else 0)


def notes(flags: str | None) -> str:
    return " · ".join(Q.FLAG_LABELS.get(f.strip(), f.strip()) for f in (flags or "").split(",") if f.strip())


count = f"<b>{len(rows):,}</b> filing{'s' if len(rows) != 1 else ''}"
if len(rows) == LIMIT:
    count += f" (newest {LIMIT:,} shown)"
if hidden:
    count += f" · {hidden:,} fund NAV notices hidden"
card.html(f'<div class="ciq-count">{count}</div>')

if not rows:
    card.html(ui.empty("No filings match these filters."))
else:
    df = pd.DataFrame({
        "NSE time": pd.to_datetime([Q.to_ist(r["published_at"]) for r in rows], utc=True).tz_convert(Q.IST),
        "Company": [r["company_name_clean"] or r["title_raw"] for r in rows],
        "Subject": [r["category"] or Q.FEED_SUBJECT.get(r["source_feed"], "") for r in rows],
        "Feed": [ui.feed_label(r["source_feed"]) for r in rows],
        "First seen": pd.to_datetime([Q.to_ist(r["first_seen_at"]) for r in rows], utc=True).tz_convert(Q.IST),
        "Source": [ui.safe_url(r["link"]) for r in rows],
        "Notes": [notes(r["flags"]) for r in rows],
    })
    key = "grid-" + str(abs(hash((tuple(sorted(chosen or [])), search, subject, window, hide))))
    event = card.dataframe(
        df, hide_index=True, width="stretch", height=600, on_select="rerun", selection_mode="single-row", key=key,
        column_config={
            "NSE time": st.column_config.DatetimeColumn("NSE time", format="D MMM YYYY, HH:mm", width=150),
            "Company": st.column_config.TextColumn("Company", width="medium"),
            "Subject": st.column_config.TextColumn("Subject", width="medium"),
            "Feed": st.column_config.TextColumn("Feed", width="small"),
            "First seen": st.column_config.DatetimeColumn("First seen", format="D MMM, HH:mm", width="small"),
            "Source": st.column_config.LinkColumn("Source", display_text="Open ↗", width="small"),
            "Notes": st.column_config.TextColumn("Notes", width="small"),
        })
    picked = event.selection.rows if event and event.selection else []
    chosen_id = rows[picked[0]]["id"] if picked else None
    if chosen_id != st.session_state.get("filings-open"):           # open once per new selection
        st.session_state["filings-open"] = chosen_id
        if chosen_id is not None:
            r = rows[picked[0]]
            ui.open_filing(chosen_id, r["company_name_clean"] or r["title_raw"])

ui.footer()
