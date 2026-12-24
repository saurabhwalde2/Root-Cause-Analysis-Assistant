"""Calls to the RCA API. The UI talks to the API only, never to the database."""

import os

import httpx
import streamlit as st

from rca.ui.text import label_safe

API = os.environ.get("API_BASE_URL", "http://127.0.0.1:8000").rstrip("/")
TIMEOUT_S = 15
COOKIE = "rca_session"  # holds the session token (see ui/sign_in.py)


def api(method: str, path: str, **kwargs: object) -> httpx.Response | None:
    """Call the API as the signed-in person; None if it cannot be reached."""
    token = st.context.cookies.get(COOKIE)
    headers = {"Authorization": f"Bearer {token}"} if token else {}
    try:
        return httpx.request(method, f"{API}{path}", timeout=TIMEOUT_S, headers=headers, **kwargs)
    except httpx.HTTPError:
        return None


def error_message(response: httpx.Response | None, default: str) -> str:
    """A readable message from an API error response, escaped for st.error (it reads Markdown)."""
    if response is None:
        return "The app's server is not answering. Please try again in a minute."
    try:
        body = response.json()
    except ValueError:  # not JSON, e.g. a proxy error page
        return label_safe(default)
    details = body.get("details")
    if not details:
        return label_safe(body.get("error", default))
    problems = []
    for detail in details:  # one refused field each, as the API lists them
        field = str((detail.get("loc") or ["the form"])[-1]).replace("_", " ")
        problems.append(f"{field}: {str(detail.get('msg')).removeprefix('Value error, ')}")
    return label_safe("Please check " + "; ".join(problems))
