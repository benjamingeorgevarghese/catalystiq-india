"""Today: what listed companies filed with NSE today, and the board meetings and ex-dates ahead."""
from datetime import datetime, time

import pandas as pd
import streamlit as st

from catalystiq.viewer import charts, ui
from catalystiq.viewer import queries as Q

now = Q.now_ist()
with ui.database() as conn:
    nums = Q.desk_numbers(conn, now)
    latest = Q.latest_filings(conn, limit=12)
    events = Q.upcoming(conn, now, days=30)
    hours = Q.hourly_counts(conn, now)
    subjects, rest_subjects, rest_filings = Q.subject_counts(conn, now)
    chart_day = now.date()
    if not nums["company_today"]:                       # nothing filed yet today: show the last day that had filings
        previous = Q.last_filing_day(conn, now)
        if previous:
            at = datetime.combine(previous, time(12), Q.IST)
            chart_day = previous
            hours = Q.hourly_counts(conn, at)
            subjects, rest_subjects, rest_filings = Q.subject_counts(conn, at)

ui.header("Today on NSE", "What listed companies have filed with NSE today, and the board meetings and ex-dates "
          "coming up. Click any filing to read it.", eyebrow=f"{now:%A}, {now.day} {now:%B %Y}")

meetings = [e for e in events if e["type"] == "Board meeting"]
exdates = [e for e in events if e["type"] == "Ex-date"]


def next_up(e: dict) -> str:
    return f'Next: <b>{ui.esc(ui.day_month(e["date"]))}</b> · {ui.esc(e["company"])}'


if nums["company_today"]:
    filed_foot = (f'<b>+{nums["routine_today"]:,}</b> mutual fund NAV notices, not counted' if nums["routine_today"]
                  else "published today, by NSE's time")
elif latest:
    first = latest[0]
    filed_foot = f'None yet · last: <b>{ui.esc(ui.when_label(first["published_at"] or first["first_seen_at"], now))}</b>'
else:
    filed_foot = "None collected yet"

st.html(ui.kpis([
    ("Company filings today", f"{nums['company_today']:,}", filed_foot),
    ("Board meetings, next 30 days", f"{len({(e['date'], e['company']) for e in meetings})}",
     next_up(meetings[0]) if meetings else "none in the next 30 days"),
    ("Ex-dates, next 30 days", f"{len(exdates)}", next_up(exdates[0]) if exdates else "none in the next 30 days"),
]))

left, right = st.container(key="split-main").columns([1.45, 1], gap="medium")
with left, st.container(key="card-latest"):
    st.html(ui.card_header("Latest company filings", "Newest first · fund NAV notices hidden"))
    st.html(ui.filing_rows(latest, now))
    st.page_link("views/filings.py", label="Search all filings", icon=":material/arrow_forward:")
with right, st.container(key="card-agenda"):
    st.html(ui.card_header("Coming up", "Board meetings and ex-dates · next 30 days"))
    st.html(ui.agenda(events, now.date()))
    st.page_link("views/corporate_actions.py", label="All corporate actions", icon=":material/arrow_forward:")

is_today = chart_day == now.date()
day_name = "Today" if is_today else f"{chart_day:%a} {ui.day_month(chart_day)}"
if not is_today:
    st.html(ui.callout("info", f"<b>No company filings yet today.</b> The charts below show {chart_day:%A}, "
                               f"{ui.esc(ui.day_month(chart_day))}, the last day with filings."))

c1, c2 = st.container(key="split-charts").columns(2, gap="medium")
total = sum(h["filings"] for h in hours)
with c1, st.container(key="card-hourly"):
    st.html(ui.card_header("Filings by hour", f"{ui.esc(day_name)} · NSE time · <b>{total}</b> filings"))
    if total:
        st.altair_chart(charts.hourly(hours), theme=None, width="stretch")
        with st.expander("Table view"):
            st.dataframe(pd.DataFrame(hours)[["window", "filings"]].rename(
                columns={"window": "Hour (IST)", "filings": "Filings"}), hide_index=True, width="stretch")
    else:
        st.html(ui.empty("No company filings collected yet."))
with c2, st.container(key="card-subjects"):
    st.html(ui.card_header("What companies filed about", f"{ui.esc(day_name)} · top subjects"))
    if subjects:
        st.altair_chart(charts.subjects(subjects), theme=None, width="stretch")
        if rest_subjects:
            st.html(f'<div class="ciq-dim">+ {rest_subjects} more subjects with {rest_filings} filings</div>')
        with st.expander("Table view"):
            st.dataframe(pd.DataFrame(subjects, columns=["subject", "filings"]).rename(
                columns={"subject": "Subject", "filings": "Filings"}), hide_index=True, width="stretch")
    else:
        st.html(ui.empty("No company filings collected yet."))

ui.footer()
