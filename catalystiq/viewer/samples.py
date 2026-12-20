"""Which fixed sample of filings the evaluation pages show. Each sample has its own labels file and guide."""
from __future__ import annotations

import streamlit as st

from catalystiq.importance import labels as L


def pick() -> str:
    """A sample picker shared by the evaluation pages; the current sample first and chosen by default."""
    order = [L.CURRENT_SAMPLE] + [v for v in reversed(list(L.SAMPLES)) if v != L.CURRENT_SAMPLE]
    if st.session_state.get("eval-sample") not in order:
        st.session_state["eval-sample"] = L.CURRENT_SAMPLE
    return st.radio("Sample", order, key="eval-sample", horizontal=True, label_visibility="collapsed",
                    format_func=lambda v: L.SAMPLES[v].title)
