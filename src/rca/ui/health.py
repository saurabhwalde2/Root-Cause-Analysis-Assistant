"""Is the system up, and how much of the AI model's daily allowance is left."""

import streamlit as st

from rca.ui.api_client import api
from rca.ui.text import short_time


def ready() -> dict | None:
    """What the API says about itself, or None (with the reason shown) if nothing can work."""
    response = api("GET", "/health")
    if response is None:
        st.error(
            "The app's server is not answering. Reload this page in a minute; if it still does "
            "not answer, tell whoever runs the app."
        )
        return None
    health = response.json()
    if not health.get("db"):
        st.error("The database is not answering. Reload this page in a minute.")
        return None
    if health.get("status") != "ok":
        st.error(
            "Another copy of the app is using this database, so this one has stopped. Tell "
            "whoever runs the app to stop one of them."
        )
        return None
    return health


def model_note(health: dict) -> None:
    """Whether the AI model is on, and how many requests are left today."""
    if not health.get("llm"):
        st.caption("AI model off: reports are still made, from the logs and known problems only.")
        return
    quota = api("GET", "/quota")
    if quota is not None and quota.status_code == 200:
        body = quota.json()
        left = sum(body["left"].values())  # another model takes over from one that runs out
        st.caption(
            f"AI model on: {left} AI requests left today (one analysis uses up to 6). "
            f"The count resets on {short_time(body['resets_at'])}."
        )
        if left == 0:
            st.warning(
                "Today's AI allowance is used up. Reports are still made, from the logs and "
                "known problems only."
            )
