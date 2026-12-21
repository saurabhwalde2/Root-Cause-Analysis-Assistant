"""The page's look: palette and the static CSS that applies it.

Cool slate paper, deep-blue ink, a deep teal for actions, and severity colours taken from how
on-call teams already read SEV levels. The serif face is kept for the incident title and the
verdict; everything else is sans, and monospace is only for log text and IDs. All three faces
ship with Streamlit, so the page loads no fonts from the internet.

The CSS is a constant: no value from the API ever reaches it (it goes through
st.markdown with unsafe_allow_html, which is only safe for static text).
"""

import streamlit as st

INK = "#1C2433"
MUTED = "#5A6576"
LINE = "#D9DEE6"
TEAL = "#0F6973"
SEVERITY_COLOURS = {"SEV1": "red", "SEV2": "orange", "SEV3": "blue", "SEV4": "gray"}
RISK_COLOURS = {"low": "green", "medium": "orange", "high": "red"}

# The mark and the name, for the sidebar and the browser tab. Kept here so nothing is downloaded.
_MARK = f"""<rect width="32" height="32" rx="7" fill="{TEAL}"/>
<circle cx="14" cy="14" r="7.5" fill="none" stroke="#fff" stroke-width="2.4"/>
<path d="M19.6 19.6 L26 26" stroke="#fff" stroke-width="3" stroke-linecap="round"/>
<path d="M9.5 14.5 h2.3 l1.6-3.6 2 6 1.4-2.4 h1.9" fill="none" stroke="#fff" stroke-width="1.6"
 stroke-linecap="round" stroke-linejoin="round"/>"""
ICON = f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 32 32">{_MARK}</svg>'
LOGO = f"""<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 176 32" width="176" height="32">
{_MARK}<text x="42" y="22.5" font-family="Georgia, serif" font-size="18" font-weight="600"
 fill="{INK}">RCA Assistant</text></svg>"""

_CSS = f"""
<style>
.block-container {{padding-top: 2rem; max-width: 1180px;}}
/* st.text is the safe way to show untrusted text; give it the body face and let it wrap. */
[data-testid="stText"] {{
  font-family: "Source Sans", "Source Sans Pro", sans-serif;
  font-size: 1rem; line-height: 1.55; white-space: pre-wrap; color: {INK};
}}
/* Streamlit sets its own face on the words inside, which would undo the faces chosen here. */
[data-testid="stText"] * {{font-family: inherit !important;}}
/* Streamlit fades captions to 60 %, too faint to read easily (contrast 4.0; 4.5 is the minimum). */
[data-testid="stCaptionContainer"] {{opacity: 1 !important;}}
[data-testid="stCaptionContainer"] :is(p, li) {{color: {MUTED};}}
.st-key-incident-title [data-testid="stText"] {{
  font-family: "Source Serif", "Source Serif Pro", serif;
  font-size: 1.9rem; line-height: 1.25; font-weight: 600;
}}
.st-key-verdict {{
  border-left: 4px solid {TEAL}; padding: 0.4rem 0 0.4rem 1.1rem; margin: 0.6rem 0 1rem 0;
}}
.st-key-verdict-cause [data-testid="stText"] {{
  font-family: "Source Serif", "Source Serif Pro", serif;
  font-size: 1.7rem; line-height: 1.3; font-weight: 600;
}}
.st-key-verdict-summary [data-testid="stText"] {{color: {MUTED}; font-size: 1.05rem;}}
.st-key-log-lines [data-testid="stText"],
.st-key-quoted [data-testid="stText"] {{
  font-family: "Source Code Pro", monospace; font-size: 0.85rem; color: {INK};
}}
[class*="st-key-fix-step-"] {{border-top: 1px solid {LINE}; padding-top: 0.7rem;}}
[class*="st-key-fix-action-"] [data-testid="stText"] {{font-weight: 600; font-size: 1.05rem;}}
[data-testid="stMetricValue"] {{font-size: 1.3rem;}}
/* Figures and their names wrap; by default Streamlit cuts them off with "…". */
[data-testid="stMetricLabel"], [data-testid="stMetricLabel"] :is(div, p),
[data-testid="stMetricValue"] * {{
  white-space: normal !important; overflow: visible !important; text-overflow: clip !important;
  min-width: 0;
}}
h1 {{font-size: 1.9rem !important;}}
</style>
"""


def apply() -> None:
    """Add the page CSS (static text only)."""
    st.markdown(_CSS, unsafe_allow_html=True)
