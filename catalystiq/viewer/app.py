"""CatalystIQ viewer - entry point.

Start it with:  python3 -m catalystiq.viewer        (opens http://localhost:8501)

Read-only: the database is opened with SQLite mode=ro, so nothing in the viewer can change it.
No AI, scoring or alerts: it shows exactly what the collector has stored.
"""
from __future__ import annotations

import sys
from pathlib import Path

import streamlit as st

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parents[1]))                 # allow `streamlit run` from any folder
from catalystiq.viewer import ui                          # noqa: E402

st.set_page_config(page_title="CatalystIQ", page_icon=str(ui.ASSETS / "mark.svg"), layout="wide",
                   initial_sidebar_state="auto")
ui.inject_css()
st.logo(str(ui.ASSETS / "logo.svg"), size="large", icon_image=str(ui.ASSETS / "mark.svg"))

# Sidebar sections: each page with its label, icon and a line on what it is for (see ui.SECTIONS).
NAV = {group: [(st.Page(HERE / "views" / file, title=f"{label} · CatalystIQ", default=file == "today.py"),
                label, icon, about) for file, label, icon, about in items]
       for group, items in ui.SECTIONS.items()}
current = st.navigation({group: [page for page, *_ in items] for group, items in NAV.items()}, position="hidden")
ui.sidebar(NAV, current)
current.run()
