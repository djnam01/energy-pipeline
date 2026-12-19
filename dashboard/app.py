"""Entry point: `streamlit run dashboard/app.py`."""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import auth
import streamlit as st
from views import feedback, health, history, market, weather

st.set_page_config(page_title="NEM energy dashboard", page_icon=":zap:", layout="wide")
st.session_state["_user_hash"] = auth.gate()

pages = [
    st.Page(market.render, title="Market now", url_path="market", default=True),
    st.Page(history.render, title="Price history", url_path="history"),
    st.Page(weather.render, title="Weather and demand", url_path="weather"),
    st.Page(health.render, title="Pipeline health", url_path="health"),
    st.Page(feedback.render, title="Feedback", url_path="feedback"),
]
st.navigation(pages).run()
