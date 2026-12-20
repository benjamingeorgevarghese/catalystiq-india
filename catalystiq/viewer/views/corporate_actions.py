"""Corporate actions: one record per action, ordered by ex-date, NSE's wording shown verbatim."""
from datetime import timedelta

import streamlit as st

from catalystiq.viewer import ui
from catalystiq.viewer import queries as Q

PAST_PREVIEW = 15
now = Q.now_ist()
today = now.date()
with ui.database() as conn:
    every = Q.corporate_actions(conn)
actions = [a for a in every if a["status"] == "event record"]
copies = len(every) - len(actions)

ui.header("Corporate actions", "Dividends, splits, bonuses, buybacks and rights issues, by ex-date, in NSE's own words. "
          "Click Details on any action for its full record.")

upcoming = sorted((a for a in actions if a["ex_date_parsed"] and a["ex_date_parsed"] >= today),
                  key=lambda a: (a["ex_date_parsed"], a["company"] or ""))
past = sorted((a for a in actions if a["ex_date_parsed"] and a["ex_date_parsed"] < today),
              key=lambda a: (a["ex_date_parsed"], a["company"] or ""), reverse=True)
undated = [a for a in actions if not a["ex_date_parsed"]]
week = [a for a in upcoming if a["ex_date_parsed"] <= today + timedelta(days=7)]
month_ago = [a for a in past if a["ex_date_parsed"] >= today - timedelta(days=30)]


def first(items: list[dict]) -> str:
    a = items[0]
    return f'Next: <b>{ui.esc(ui.day_month(a["ex_date_parsed"]))}</b> · {ui.esc(a["company"])}'


st.html(ui.kpis([
    ("Upcoming ex-dates", f"{len(upcoming)}", first(upcoming) if upcoming else "none in the data so far"),
    ("In the next 7 days", f"{len(week)}", first(week) if week else "nothing this week"),
    ("Past 30 days", f"{len(month_ago)}", "ex-date already passed"),
    ("In total", f"{len(actions)}", f"{copies} older duplicates hidden" if copies else "one record per action"),
]))

kinds_present = [k for k in (*Q.ACTION_KINDS, "Other") if any(k in a["kinds"] for a in actions)]
c1, c2 = st.columns([1.6, 3], vertical_alignment="center")
query = c1.text_input("Company", placeholder="Filter by company", icon=":material/search:",
                      label_visibility="collapsed", key="ca-search").strip().lower()
kinds = c2.pills("Kinds", kinds_present, selection_mode="multi", label_visibility="collapsed", key="ca-kinds")


def keep(a: dict) -> bool:
    return (not query or query in (a["company"] or "").lower()) and (not kinds or bool(set(kinds) & set(a["kinds"])))


def rows(items: list[dict]) -> None:
    for a in items:
        with st.container(key=f"carow-{a['id']}"):
            left, right = st.columns([1, 0.12], vertical_alignment="top")
            left.html(ui.ca_row(a, today))
            if right.button("Details", key=f"ca-open-{a['id']}", type="tertiary"):
                ui.open_filing(a["id"], a["company"])


shown_up, shown_past = [a for a in upcoming if keep(a)], [a for a in past if keep(a)]
with st.container(key="card-ca-upcoming"):
    st.html(ui.card_header("Upcoming", f"{len(shown_up)} ex-date{'s' if len(shown_up) != 1 else ''}"))
    if shown_up:
        rows(shown_up)
    else:
        st.html(ui.empty("No upcoming ex-dates in the data collected so far." if not (query or kinds)
                         else "No upcoming ex-dates match these filters."))

with st.container(key="card-ca-past"):
    st.html(ui.card_header("Past", f"{len(shown_past)} action{'s' if len(shown_past) != 1 else ''}"))
    if not shown_past:
        st.html(ui.empty("No past corporate actions match these filters."))
    show_all = len(shown_past) <= PAST_PREVIEW or st.session_state.get("ca-all", False)
    rows(shown_past if show_all else shown_past[:PAST_PREVIEW])
    if len(shown_past) > PAST_PREVIEW:
        st.toggle(f"Show all {len(shown_past)}", key="ca-all")

if undated:
    with st.container(key="card-ca-undated"):
        st.html(ui.card_header("Ex-date not given", f"{len(undated)}"))
        rows([a for a in undated if keep(a)])

st.html(ui.callout("info", "<b>About NSE's times on this feed.</b> They change every time NSE rebuilds the feed, so each "
                           "action is kept as one record and every time seen is listed in its details. "
                           + (f"{copies} duplicate records created before the identity fix are kept unchanged as "
                              "evidence and left out of this list." if copies else "")))
ui.footer()
