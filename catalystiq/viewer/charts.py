"""Charts for the viewer (Altair), styled to the app palette.

Both charts are single-series, so they use one colour (series slot 1) and no legend; the card
title names what is plotted. Thin bars with a 4px rounded data end, hairline grid, hover
tooltips, and a table view beside every chart (rendered by the page).
"""
from __future__ import annotations

import altair as alt
import pandas as pd

from catalystiq.viewer import ui


def _finish(chart: alt.Chart, height: int) -> alt.Chart:
    return (chart.properties(height=height, background="transparent",
                             padding={"left": 0, "right": 4, "top": 6, "bottom": 0})
            .configure(font=ui.FONT)
            .configure_view(strokeWidth=0)
            .configure_axis(labelColor=ui.INK_2, labelFontSize=11, titleColor=ui.INK_3, titleFontSize=11,
                            titleFontWeight=500, gridColor=ui.LINE, gridWidth=1, domainColor=ui.LINE_2,
                            tickColor=ui.LINE_2, labelPadding=6)
            .configure_text(font=ui.FONT))


def hourly(rows: list[dict]) -> alt.Chart:
    """Company filings per IST hour today, 24 columns."""
    df = pd.DataFrame(rows)
    hover = alt.selection_point(on="pointerover", fields=["hour"], empty=False, clear="pointerout")
    bars = alt.Chart(df).mark_bar(cornerRadiusTopLeft=4, cornerRadiusTopRight=4,
                                  width=alt.RelativeBandSize(0.62)).encode(
        x=alt.X("hour:O", title="Hour of the day (IST)", sort=list(range(24)),
                axis=alt.Axis(labelAngle=0, ticks=False,
                              labelExpr="datum.value % 3 === 0 ? (datum.value < 10 ? '0' : '') + datum.value + ':00' : ''")),
        y=alt.Y("filings:Q", title=None, axis=alt.Axis(tickCount=4, format="d", domain=False, ticks=False)),
        color=alt.condition(hover, alt.value(ui.BAR_HOVER), alt.value(ui.BAR)),
        tooltip=[alt.Tooltip("window:N", title="Hour (IST)"), alt.Tooltip("filings:Q", title="Filings")],
    ).add_params(hover)
    return _finish(bars, 232)


def subjects(rows: list[dict]) -> alt.Chart:
    """Today's company filings by subject, ranked, value at each bar's tip."""
    df = pd.DataFrame(rows)
    top = int(df["filings"].max()) if len(df) else 1
    base = alt.Chart(df).encode(
        y=alt.Y("subject:N", sort=df["subject"].tolist(), title=None,
                axis=alt.Axis(labelLimit=230, labelPadding=10, ticks=False, domain=False, labelFontSize=11.5)),
        x=alt.X("filings:Q", title=None, axis=None, scale=alt.Scale(domain=[0, top * 1.18], nice=False)))
    hover = alt.selection_point(on="pointerover", fields=["subject"], empty=False, clear="pointerout")
    bars = base.mark_bar(cornerRadiusTopRight=4, cornerRadiusBottomRight=4, height=alt.RelativeBandSize(0.58)).encode(
        color=alt.condition(hover, alt.value(ui.BAR_HOVER), alt.value(ui.BAR)),
        tooltip=[alt.Tooltip("subject:N", title="Subject"), alt.Tooltip("filings:Q", title="Filings")],
    ).add_params(hover)
    labels = base.mark_text(align="left", baseline="middle", dx=6, fontSize=11, color=ui.INK_2).encode(text="filings:Q")
    return _finish(bars + labels, max(60, 30 * len(df)))
