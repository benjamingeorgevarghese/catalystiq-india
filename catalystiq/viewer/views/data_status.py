"""Data status: is the data complete and current? Feed status, collection coverage and every run."""
from datetime import timedelta

import pandas as pd
import streamlit as st

from catalystiq.viewer import ui
from catalystiq.viewer import queries as Q

now = Q.now_ist()
with ui.database() as conn:
    s = Q.summary(conn)
    health = Q.feed_health(conn)
    days = Q.collection_days(conn, now, days=30)
    gaps = Q.collection_gaps(conn, min_gap=timedelta(hours=6))
    log = Q.fetch_log(conn, limit=300)

ui.header("Data status", "Whether CatalystIQ's copy of NSE's feeds is complete and up to date: each feed, the last "
          "30 days of collection, any gaps, and every collector run.")

if health:
    st.html(ui.feed_cards(health, now))
else:
    st.html(ui.empty("The collector has not run yet."))

c1, c2 = st.container(key="split-status").columns([1.55, 1], gap="medium")
with c1, st.container(key="card-coverage"):
    ran = sum(1 for d in days if d["runs"])
    st.html(ui.card_header("Collection, last 30 days", f"Collector ran on <b>{ran}</b> of {len(days)} days"))
    st.html(ui.coverage(days))
    for g in gaps[-3:][::-1]:
        start, end = Q.to_ist(g["from"]), Q.to_ist(g["to"])
        st.html(ui.callout("warn", f"<b>No collection for {ui.esc(ui.span(end - start))}</b>, from "
                                   f"{ui.esc(ui.full_when(start))} to {ui.esc(ui.full_when(end))}. NSE's feeds only keep "
                                   "recent items, so filings published in this gap may be missing."))
with c2, st.container(key="card-refresh"):
    st.html(ui.card_header("Get the latest data"))
    st.html('<p class="ciq-p">This viewer only reads. To fetch new filings from NSE, run the collector in a '
            'terminal from the project folder, then press Refresh.</p>')
    st.code("python3 -m catalystiq.collectors.nse_announcements", language="bash", wrap_lines=True)
    st.html('<dl class="ciq-dl">'
            f'<dt>Records</dt><dd>{s["announcements"]:,}</dd>'
            f'<dt>Forms seen</dt><dd>{s["variants"]:,}</dd>'
            f'<dt>First collection</dt><dd>{ui.esc(ui.full_when(s["first_fetch_at"]))}</dd>'
            f'<dt>Schema</dt><dd>v{s["schema"]} · opened read-only</dd></dl>')

with st.container(key="card-runs"):
    st.html(ui.card_header("Run log", f"<b>{s['fetches']:,}</b> fetches · {s['fetch_errors']} errors · newest first"))
    if log:
        df = pd.DataFrame({
            "Run at": pd.to_datetime([Q.to_ist(r["fetched_at"]) for r in log], utc=True).tz_convert(Q.IST),
            "Feed": [ui.feed_label(r["feed_name"]) for r in log],
            "Status": [r["status"] for r in log],
            "HTTP": [r["http_status"] for r in log],
            "In feed": [r["items_seen"] for r in log],
            "New": [r["items_new"] for r in log],
            "New forms": [r["items_new_variants"] for r in log],
            "NSE rebuilt feed": pd.to_datetime([Q.to_ist(r["feed_built_at"]) for r in log], utc=True).tz_convert(Q.IST),
            "Took (ms)": [r["duration_ms"] for r in log],
            "Error": [r["error_kind"] or r["error"] or "" for r in log],
        })
        st.dataframe(df, hide_index=True, width="stretch", height=380, column_config={
            "Run at": st.column_config.DatetimeColumn("Run at", format="D MMM YYYY, HH:mm:ss"),
            "NSE rebuilt feed": st.column_config.DatetimeColumn("NSE rebuilt feed", format="D MMM, HH:mm"),
        })
    else:
        st.html(ui.empty("No runs recorded yet."))

ui.footer()
