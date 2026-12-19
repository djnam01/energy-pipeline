"""Page 5: feedback form (insert-only for the dashboard DB role)."""
import data
import queries
import streamlit as st


def render():
    st.title("Feedback")
    st.write("This is a portfolio project. A line or two on what is useful or confusing "
             "helps a lot.")
    user = st.session_state.get("_user_hash")
    with st.form("feedback", clear_on_submit=True):
        rating = st.slider("How useful is this dashboard?", 1, 5, 4)
        comment = st.text_area("Comments (optional)", max_chars=1000)
        if st.form_submit_button("Send"):
            try:
                queries.add_feedback(data.db(), user, rating, comment)
                st.success("Thanks, that was recorded.")
            except Exception as e:  # noqa: BLE001 - show a friendly error, log the type
                print("feedback failed:", type(e).__name__)
                st.error("Sorry, feedback could not be saved right now.")
