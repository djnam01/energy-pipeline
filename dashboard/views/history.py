"""Page 2: price history and spikes."""
import altair as alt
import streamlit as st
from data import cached
from queries import SPIKE_THRESHOLD


def render():
    st.title("Price history")
    days = st.select_slider("Window (days)", [7, 14, 30, 60, 90], value=30)
    d = cached("daily_prices", days)
    if d.empty:
        st.warning("No data yet.")
        return
    regions = st.multiselect("Regions", sorted(d["region"].unique()),
                             default=["VIC1", "NSW1"])
    d = d[d["region"].isin(regions)]
    st.subheader("Daily average price")
    st.altair_chart(alt.Chart(d).mark_line(point=True).encode(
        x=alt.X("day:T", title="Day"), y=alt.Y("avg_rrp:Q", title="Average ($/MWh)"),
        color="region:N", tooltip=["day:T", "region", "avg_rrp", "max_rrp"]),
        width="stretch")
    c1, c2 = st.columns(2)
    with c1:
        st.subheader(f"Spike intervals (> ${SPIKE_THRESHOLD:,.0f})")
        st.caption("Number of 5-minute intervals per day above the threshold.")
        st.altair_chart(alt.Chart(d).mark_bar().encode(
            x="day:T", y=alt.Y("spike_intervals:Q", title="Intervals"), color="region:N",
            tooltip=["day:T", "region", "spike_intervals", "max_rrp"]), width="stretch")
    with c2:
        st.subheader("Negative-price intervals")
        st.caption("Intervals with price below $0, typically midday solar oversupply.")
        st.altair_chart(alt.Chart(d).mark_bar().encode(
            x="day:T", y=alt.Y("negative_intervals:Q", title="Intervals"), color="region:N",
            tooltip=["day:T", "region", "negative_intervals", "min_rrp"]), width="stretch")
    summary = d.groupby("region").agg(
        avg_price=("avg_rrp", "mean"), max_price=("max_rrp", "max"),
        min_price=("min_rrp", "min"), spike_intervals=("spike_intervals", "sum"),
        negative_intervals=("negative_intervals", "sum")).round(1)
    st.subheader("Summary for the selected window")
    st.dataframe(summary, width="stretch")
