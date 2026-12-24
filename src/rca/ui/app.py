"""The page as it is started: Streamlit, plus the sign-in pages in front of it.

uv run streamlit run src/rca/ui/app.py      (host)
docker compose up -d ui                     (Docker, http://127.0.0.1:8501)
"""

from pathlib import Path

import streamlit as st
from starlette.middleware import Middleware

from rca.ui import sign_in

app = st.App(
    Path(__file__).with_name("streamlit_app.py"),
    routes=sign_in.ROUTES,
    middleware=[Middleware(sign_in.SendToSignIn)],
)
