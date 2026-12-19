"""Connection + cached queries for the Streamlit app."""
from __future__ import annotations

import os
import sys
from pathlib import Path

import streamlit as st

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
sys.path.insert(0, str(Path(__file__).resolve().parent))

import queries

from pipeline import store


def _target() -> str:
    """DASHBOARD_DB (explicit override, used by tests) > secrets > DATABASE_URL > local file."""
    if os.environ.get("DASHBOARD_DB"):
        return os.environ["DASHBOARD_DB"]
    try:
        if "database_url" in st.secrets:
            return st.secrets["database_url"]
    except FileNotFoundError:  # no secrets file in local dev
        pass
    return os.environ.get("DATABASE_URL") or "data/energy.duckdb"


@st.cache_resource(ttl=600)
def _connect():
    # ensure_schema=False: the production role is read-mostly and cannot CREATE.
    return store.connect(_target(), ensure_schema=False)


def db():
    """Cached connection; reconnect if Neon dropped it after autosuspend."""
    d = _connect()
    try:
        d.execute("SELECT 1").fetchall()
        d.commit()
    except Exception:  # noqa: BLE001 - any dropped connection: reconnect once
        _connect.clear()
        d = _connect()
    return d


@st.cache_data(ttl=300, show_spinner=False)
def cached(name: str, *args):
    return getattr(queries, name)(db(), *args)
