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
FIELD_LINE = "#7F8A99"  # around boxes to type in: 3:1 against white, so they are seen as boxes
# One meaning per colour, in labels and charts alike. Red is for critical incidents and errors.
SEVERITY_COLOURS = {"SEV1": "red", "SEV2": "orange", "SEV3": "yellow", "SEV4": "gray"}
STATUS_COLOURS = {"open": "gray", "in_progress": "blue", "resolved": "green"}
RISK_COLOURS = {"low": "gray", "medium": "yellow", "high": "orange"}
LEVEL_COLORS = {
    "critical": "#dc3c3d",
    "high": "#f18a59",
    "medium": "#f2a600",
    "low": "#8a8a8a",
    "unknown": "#c3cad5",
}
RESOLUTION_COLORS = {"resolved": "#0aac23", "in_progress": "#257de0", "unresolved": "#8a94a3"}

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
/* Boxes to type or choose in are white with a visible edge, as on the sign-in page. */
[data-testid="stTextInputRootElement"], [data-testid="stTextAreaRootElement"],
[data-testid="stDateInputField"], [data-testid="stTimeInputTimeDisplay"],
[data-testid="stFileUploaderDropzone"], [data-testid="stSelectbox"] [role="group"],
[data-testid="stMultiSelect"] [role="group"] {{
  background-color: #fff; border-color: {FIELD_LINE};
}}
[data-testid="stRadioOption"]:not([data-selected]) > div > div:first-child {{
  border-color: {FIELD_LINE};
}}
/* The incident number is the page's heading for screen readers; the title is what is read first. */
.st-key-incident-id h1 {{
  font-family: "Source Sans", "Source Sans Pro", sans-serif; font-size: 0.875rem;
  font-weight: 600; color: {MUTED}; padding: 0;
}}
.st-key-incident-title [data-testid="stText"] {{
  font-family: "Source Serif", "Source Serif Pro", serif;
  font-size: 1.875rem; line-height: 1.25; font-weight: 600;
}}
.st-key-verdict-cause [data-testid="stText"] {{
  font-family: "Source Serif", "Source Serif Pro", serif;
  font-size: 1.5rem; line-height: 1.3; font-weight: 600;
}}
.st-key-review-notice {{background: #FFF6DD; border-color: #E5CE8F;}}
.st-key-review-notice-title [data-testid="stText"],
[class*="st-key-fix-action-"] [data-testid="stText"] {{font-weight: 600;}}
[class*="st-key-bullets-"] [data-testid="stText"] {{padding-left: 1rem; text-indent: -0.8rem;}}
.st-key-log-lines [data-testid="stText"],
.st-key-quoted [data-testid="stText"] {{
  font-family: "Source Code Pro", monospace; font-size: 0.85rem; color: {INK};
}}
[class*="st-key-fix-step-"] {{border-top: 1px solid {LINE}; padding-top: 0.7rem;}}
/* The steps of an analysis, as one line with a dot at each step. */
.st-key-timeline {{border-left: 2px solid {LINE}; margin-left: 0.4rem; padding-left: 1rem;}}
.st-key-timeline [data-testid="stExpander"] {{position: relative;}}
.st-key-timeline [data-testid="stExpander"]::before {{
  content: ""; position: absolute; left: calc(-1rem - 6px); top: 0.85rem; width: 10px;
  height: 10px; border-radius: 50%; background: {TEAL};
}}
.st-key-timeline [data-testid="stExpander"] details {{border: 0; background: none;}}
/* The list of incidents: one line each, with thin lines between them. */
[class*="st-key-incident-row-"] {{border-top: 1px solid {LINE}; padding: 0.45rem 0;}}
[class*="st-key-row-open-"] button {{
  padding: 0; min-height: 0; text-align: left; justify-content: flex-start;
}}
[class*="st-key-row-open-"] button p {{font-weight: 600; white-space: normal;}}
/* The dashboard's figures are buttons that filter the list. */
[class*="st-key-tile-"] button {{padding: 0.7rem 0.75rem; text-align: left;}}
[class*="st-key-tile-"] button > div {{width: 100%; justify-content: flex-start;}}
[class*="st-key-tile-"] button p {{font-size: 0.875rem;}}
/* Their names wrap too, and so do labels like "Medium (SEV3)". */
[class*="st-key-tile-"] button :is(div, span, p), .stMarkdownBadge {{
  white-space: normal !important; overflow: visible !important; text-overflow: clip !important;
}}
[class*="st-key-tile-"] button strong {{display: block; font-size: 1.75rem; line-height: 1.2;}}
[data-testid="stMetricValue"] {{font-size: 1.25rem;}}
/* Figures and their names wrap; by default Streamlit cuts them off with "…". */
[data-testid="stMetricLabel"], [data-testid="stMetricLabel"] :is(div, p),
[data-testid="stMetricValue"] * {{
  white-space: normal !important; overflow: visible !important; text-overflow: clip !important;
  min-width: 0;
}}
@media (max-width: 640px) {{
  .block-container {{padding-top: 4rem;}}  /* clear of the bar with the logo */
  /* On a phone a row is the title with its labels under it, not five stacked blocks. */
  .st-key-incident-columns {{display: none;}}
  [class*="st-key-incident-row-"] [data-testid="stColumn"] {{
    flex: 0 0 auto; width: auto; min-width: 0;
  }}
  [class*="st-key-incident-row-"] [data-testid="stColumn"]:first-child {{flex-basis: 100%;}}
  /* The figures stay two by two. */
  .st-key-tiles [data-testid="stColumn"] {{
    flex: 1 1 calc(50% - 1rem); width: auto; min-width: 0;
  }}
}}
</style>
"""


def apply() -> None:
    """Add the page CSS (static text only)."""
    st.markdown(_CSS, unsafe_allow_html=True)


def label(text: str) -> None:
    """A small bold heading over a value (static text only)."""
    st.markdown(f":small[**{text}**]")


def bullets(items: list[str], key: str) -> None:
    """A bulleted list of untrusted text; long lines are indented under their own bullet."""
    with st.container(key=f"bullets-{key}", gap="xxsmall"):
        for item in items:
            st.text(f"\u2022 {item}")
