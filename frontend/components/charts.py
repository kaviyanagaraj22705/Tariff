"""Apache ECharts bar charts (via streamlit-echarts). Accessible: ECharts aria is on and a text description is shown."""
from __future__ import annotations

import pandas as pd
import streamlit as st
from streamlit_echarts import st_echarts

PALETTE = ["#2f6fdb", "#e08a1e", "#2a9d6f", "#c2410c", "#7c5cd6"]


def bar(data: pd.DataFrame, description: str, horizontal: bool = False, height: int = 300, key: str | None = None) -> None:
    """data: index = categories, each column = one series."""
    cats = [str(i) for i in data.index]
    series = [dict(name=str(col), type="bar", data=[float(v) for v in data[col]],
                   label=dict(show=len(cats) <= 6, position="right" if horizontal else "top"),
                   itemStyle=dict(color=PALETTE[i % len(PALETTE)]))
              for i, col in enumerate(data.columns)]
    cat_axis = dict(type="category", data=cats, axisLabel=dict(interval=0, width=140, overflow="truncate"))
    val_axis = dict(type="value")
    option = dict(
        aria=dict(enabled=True, description=description),
        tooltip=dict(trigger="axis", axisPointer=dict(type="shadow")),
        legend=dict(show=len(series) > 1, top=0),
        grid=dict(left=8, right=24, top=36 if len(series) > 1 else 16, bottom=8, containLabel=True),
        xAxis=val_axis if horizontal else cat_axis,
        yAxis=cat_axis if horizontal else val_axis,
        series=series, backgroundColor="transparent")
    if horizontal:
        option["yAxis"]["inverse"] = True
    st_echarts(options=option, height=f"{height}px", key=key)
    st.caption(description)
