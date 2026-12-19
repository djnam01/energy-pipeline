"""Optional OIDC sign-in via Streamlit's st.login().

Enabled only when an [auth] section exists in secrets, so local dev and tests run open.
We never store emails: only a short SHA-256 prefix, to count distinct users.
"""
from __future__ import annotations

import data
import queries
import streamlit as st


def auth_enabled() -> bool:
    try:
        return "auth" in st.secrets
    except Exception:  # noqa: BLE001 - no secrets file means open dev mode
        return False


def gate() -> str | None:
    """Return the user's hash (or None in open dev mode). Stops the script if not signed in."""
    if not auth_enabled():
        return None
    if not getattr(st.user, "is_logged_in", False):  # fail closed
        st.title("Australian electricity market dashboard")
        st.write("Live NEM prices and demand, joined to weather. Sign in to continue.")
        st.button("Sign in with Google", on_click=st.login, type="primary")
        st.caption("Only a one-way hash of your email is stored, to count unique users.")
        st.stop()
    user = queries.hash_user(st.user.email)
    if not st.session_state.get("_visit_logged"):
        try:
            queries.log_visit(data.db(), user)
        except Exception as e:  # noqa: BLE001 - usage logging must never break the app
            print("visit log failed:", type(e).__name__)
        st.session_state["_visit_logged"] = True
    with st.sidebar:
        st.caption(f"Signed in as {st.user.email}")
        st.button("Sign out", on_click=st.logout)
    return user
