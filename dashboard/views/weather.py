"""Page 3: demand versus temperature."""
import altair as alt
import pandas as pd
import streamlit as st
from data import cached

PERIODS = {
    "All hours": range(24),
    "Overnight (0-5)": range(6),
    "Morning (6-11)": range(6, 12),
    "Afternoon (12-17)": range(12, 18),
    "Evening (18-23)": range(18, 24),
}


def band_table(df: pd.DataFrame, hours, width: int = 2) -> pd.DataFrame:
    """Mean demand per `width`-degree temperature band for the chosen hours of day."""
    f = df[df["hour_of_day"].isin(list(hours))].copy()
    f["band_low"] = (f["temperature_c"] // width) * width
    out = f.groupby("band_low").agg(mean_demand_mw=("demand_mw", "mean"),
                                    hours=("demand_mw", "size")).reset_index()
    out["band"] = out["band_low"].map(lambda b: f"{b:.0f} to {b + width:.0f}")
    return out


def render():
    st.title("Weather and demand")
    st.write("Demand is not linear in temperature: it rises in both cold and hot weather, "
             "and the shape changes through the day. So a single correlation number is "
             "misleading. Instead, compare mean demand per temperature band.")
    region = st.selectbox("Region", ["VIC1", "NSW1", "QLD1", "SA1", "TAS1"])
    period = st.radio("Time of day", list(PERIODS), horizontal=True)
    df = cached("demand_vs_temperature", region)
    if df.empty:
        st.warning("No joined weather/demand data yet.")
        return
    t = band_table(df, PERIODS[period])
    t = t[t["hours"] >= 5]  # hide bands with too few hours to be meaningful
    st.altair_chart(alt.Chart(t).mark_bar().encode(
        x=alt.X("band:N", sort=alt.SortField("band_low"), title="Temperature band (\u00b0C)"),
        y=alt.Y("mean_demand_mw:Q", title="Mean demand (MW)"),
        tooltip=["band", "mean_demand_mw", "hours"]), width="stretch")
    st.caption(f"{int(t['hours'].sum()):,} hourly observations. Bands with fewer than 5 hours "
               "are hidden. Temperature is for the region's capital city only, so this is an "
               "approximation of regional weather.")
    with st.expander("Hourly scatter (sample)"):
        sample = df if len(df) < 1500 else df.sample(1500, random_state=0)
        st.altair_chart(alt.Chart(sample).mark_circle(opacity=0.4).encode(
            x=alt.X("temperature_c:Q", title="Temperature (\u00b0C)"),
            y=alt.Y("demand_mw:Q", title="Demand (MW)", scale=alt.Scale(zero=False)),
            color=alt.Color("hour_of_day:Q", title="Hour"),
            tooltip=["hr:T", "temperature_c", "demand_mw"]), width="stretch")
