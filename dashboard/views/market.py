"""Page 1: what is happening in the market now."""
import altair as alt
import streamlit as st
from data import cached

REGION_NAMES = {"NSW1": "NSW", "QLD1": "QLD", "SA1": "SA", "TAS1": "TAS", "VIC1": "VIC"}


PRICE_TICKS = [-1000, -100, -10, 0, 10, 100, 1000, 10000]


def money(x: float) -> str:
    return f"-${abs(x):,.2f}" if x < 0 else f"${x:,.2f}"


def render():
    st.title("Market now")
    snap = cached("snapshot")
    if snap.empty:
        st.warning("No data yet.")
        return
    st.caption(f"Latest interval ending {snap['settlement_ts'].max():%Y-%m-%d %H:%M} "
               "NEM time (AEST, UTC+10, no daylight saving). Prices in $/MWh.")
    cols = st.columns(len(snap))
    for col, r in zip(cols, snap.itertuples(), strict=True):
        col.metric(REGION_NAMES.get(r.region, r.region), money(r.rrp),
                   help=f"Demand {r.total_demand_mw:,.0f} MW, solar {r.solar_mw:,.0f} MW, "
                        f"wind {r.wind_mw:,.0f} MW, {r.temperature_c:.1f} C")
        col.caption(f"{r.total_demand_mw:,.0f} MW | {r.temperature_c:.0f}\u00b0C")

    series = cached("recent_series", 24)
    regions = st.multiselect("Regions", list(REGION_NAMES), default=["VIC1"],
                             format_func=REGION_NAMES.get)
    s = series[series["region"].isin(regions)]
    st.subheader("Last 24 hours")
    st.caption("Price uses a symmetric-log axis so $20,000 spikes and negative prices are "
               "both visible.")
    price = alt.Chart(s).mark_line().encode(
        x=alt.X("settlement_ts:T", title="NEM time"),
        y=alt.Y("rrp:Q", title="Price ($/MWh)", scale=alt.Scale(type="symlog"),
                axis=alt.Axis(values=PRICE_TICKS)),
        color="region:N", tooltip=["settlement_ts:T", "region", "rrp"])
    demand = alt.Chart(s).mark_line().encode(
        x=alt.X("settlement_ts:T", title="NEM time"),
        y=alt.Y("total_demand_mw:Q", title="Demand (MW)", scale=alt.Scale(zero=False)),
        color="region:N", tooltip=["settlement_ts:T", "region", "total_demand_mw"])
    st.altair_chart(price, width="stretch")
    st.altair_chart(demand, width="stretch")
