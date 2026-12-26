"""Page 4: pipeline health, the engineering evidence."""
from datetime import UTC, datetime, timedelta

import streamlit as st
from data import cached


def render():
    st.title("Pipeline health")
    st.write("Data is pulled from AEMO NEMweb and Open-Meteo by a GitHub Actions schedule "
             "(requested every 30 minutes; on the free tier it actually runs every few "
             "hours, so data age below can reach several hours). Each run ends with "
             "automated data-quality checks.")
    latest = cached("latest_ts")
    if latest is not None:
        age = (datetime.now(UTC).replace(tzinfo=None) + timedelta(hours=10)) - latest
        st.metric("Data age (minutes)", f"{age.total_seconds() / 60:.0f}",
                  help="Time since the latest 5-minute interval, in NEM time.")
    q = cached("latest_quality")
    if not q.empty:
        passed = int(q["passed"].sum())
        st.subheader(f"Latest quality checks: {passed}/{len(q)} passed")
        q = q.assign(status=q["passed"].map({True: "PASS", False: "FAIL"}))
        st.dataframe(q[["status", "check_name", "severity", "detail"]],
                     hide_index=True, width="stretch")
        st.caption(f"Run at {q['run_ts'].max():%Y-%m-%d %H:%M} UTC")
    st.subheader("Stored data")
    st.dataframe(cached("table_stats"), hide_index=True, width="stretch")
    st.subheader("Recent loads")
    st.dataframe(cached("recent_loads", 10), hide_index=True, width="stretch")
