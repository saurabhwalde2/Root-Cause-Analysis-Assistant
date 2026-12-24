"""The Knowledge base page: find a document, add one, or write a new version of one.

What is written here is a draft. A lead approves it on the Learned fixes page and `rca-kb-learn`
publishes it. Documents are shown with st.text, never as Markdown: people and files wrote them.
"""

import math
import re

import streamlit as st
import yaml

from rca.rag.chunking import FRONT_MATTER, fix_steps
from rca.ui.api_client import api, error_message
from rca.ui.learned_view import (
    CATEGORIES,
    ERROR_CODE,
    LIMITS,
    SERVICES,
    document_text,
    draft_fields,
)
from rca.ui.text import category_name, label_safe, system_name

PAGE_SIZE = 25
MAX_FILE_MB = 1
WRITING_KEY = "kb_writing"  # the draft being written: {"replaces", "start", "kept"}
SAVED_KEY = "kb_saved"
EMPTY = {
    "title": "",
    "category": None,
    "origin_service": None,
    "error_codes": [],
    "symptoms": "",
    "cause": "",
    "fix": "",
    "verification": "",
}
# The headings a file may use for each field, in lower case.
HEADINGS = {
    "symptoms": "symptoms",
    "what users saw": "symptoms",
    "root cause": "cause",
    "cause": "cause",
    "what caused it": "cause",
    "resolution": "fix",
    "fix": "fix",
    "steps": "fix",
    "what fixed it": "fix",
    "verification": "verification",
    "how you confirmed it was fixed": "verification",
}
_HEADING = re.compile(r"(?m)^#{1,6}[ \t]+(.+)$")


def read_file(text: str) -> tuple[dict, list[str]]:
    """The form's starting values from a Markdown or text file, and what could not be used.

    A file laid out like the knowledge base's own (labels between `---` lines, then `##`
    sections) fills every field. Text without any known heading goes into the fix.
    """
    raw = text.replace("\r\n", "\n")
    notes: list[str] = []
    match = FRONT_MATTER.match(raw)
    labels = _labels(match.group(1), notes) if match else {}
    before, *parts = _HEADING.split(raw[match.end() :] if match else raw)
    start = EMPTY | labels
    known = any(heading.strip().lower() in HEADINGS for heading in parts[::2])
    if not known:
        start["fix"] = raw[match.end() :].strip() if match else raw.strip()
    else:
        if before.strip():
            notes.append("the text above the first heading")
        for number, (heading, body) in enumerate(zip(parts[::2], parts[1::2], strict=True)):
            field = HEADINGS.get(heading.strip().lower())
            if field:
                start[field] = f"{start[field]}\n{body.strip()}".strip()
            elif number == 0 and not start["title"] and not body.strip():
                start["title"] = heading.strip()
            else:
                notes.append(f"the section {heading.strip()}")
    for field, limit in LIMITS.items():
        if len(start[field]) > limit:
            start[field] = start[field][:limit]
            notes.append(f"the {field} after {limit:,} characters")
    return start, notes


def _labels(header: str, notes: list[str]) -> dict:
    """The labels at the top of a file that the form has a field for."""
    try:
        meta = yaml.safe_load(header)
    except yaml.YAMLError:
        meta = None
    if not isinstance(meta, dict):
        notes.append("the labels at the top")
        return {}
    services = [name for name in _texts(meta.get("services")) if name in SERVICES]
    codes = [code for code in _texts(meta.get("error_codes")) if ERROR_CODE.match(code)]
    category = meta.get("category")
    # The form has one system and no field for a type or system the app does not know.
    unused = {
        "category": [category] if category and category not in CATEGORIES else [],
        "services": [name for name in _texts(meta.get("services")) if name not in services[:1]],
        "error codes": [code for code in _texts(meta.get("error_codes")) if code not in codes[:5]],
    }
    notes += [f"{name} {', '.join(map(str, left))}" for name, left in unused.items() if left]
    return {
        "title": str(meta.get("title") or ""),
        "category": category if category in CATEGORIES else None,
        "origin_service": services[0] if services else None,
        "error_codes": codes[:5],
    }


def _texts(value: object) -> list[str]:
    """The texts in a list; an empty list for anything else."""
    return [item for item in value if isinstance(item, str)] if isinstance(value, list) else []


def from_document(document: dict) -> tuple[dict, list[str]]:
    """The form's starting values from a stored document, and its sections kept as they are."""
    sections = document["sections"]
    services = [name for name in document["services"] if name in SERVICES]
    start = {
        "title": document["title"],
        "category": document["category"] if document["category"] in CATEGORIES else None,
        "origin_service": services[0] if services else None,
        "error_codes": document["error_codes"][:5],
        "symptoms": sections.get("Symptoms", ""),
        "cause": sections.get("Root cause", ""),
        "fix": "\n".join(fix_steps(sections.get("Resolution", ""))),
        "verification": sections.get("Verification", ""),
    }
    shown = ("Symptoms", "Root cause", "Resolution", "Verification", "Source")
    return start, [heading for heading in sections if heading not in shown]


def render_page() -> None:
    """The list of documents, or the form while one is being written."""
    st.title("Knowledge base", anchor=False)
    saved = st.session_state.pop(SAVED_KEY, None)
    if saved:
        st.toast(saved)
    if WRITING_KEY in st.session_state:
        _write(st.session_state[WRITING_KEY])
        return
    st.caption(
        "The documents the assistant searches for known problems and fixes. A new or updated one "
        "is used after a lead approves it on Learned fixes and it is published."
    )
    if st.button("Add document", type="primary", icon=":material/add:"):
        st.session_state[WRITING_KEY] = {"replaces": None, "start": EMPTY, "kept": []}
        st.rerun()
    _list()


def _list() -> None:
    """The documents that match the search, a page at a time."""
    text = st.text_input(
        "Find a document", placeholder="Title, ID, system or error code", max_chars=100
    ).strip()
    # Keyed by the search, so a new search starts at its first page.
    page_key = f"kb_page_{text}"
    page = st.session_state.get(page_key, 1)
    params: dict[str, object] = {"limit": PAGE_SIZE, "offset": (page - 1) * PAGE_SIZE}
    if text:
        params["text"] = text
    response = api("GET", "/kb-documents", params=params)
    if response is None or response.status_code != 200:
        st.error(error_message(response, "Could not load the documents."))
        return
    total = int(response.headers["x-total-count"])
    st.caption(f"{total} document{'' if total == 1 else 's'}")
    for document in response.json():
        _card(document)
    if total > PAGE_SIZE:
        st.pagination(math.ceil(total / PAGE_SIZE), key=page_key)


def _card(document: dict) -> None:
    """One document's labels; its text and the update button once it is opened."""
    doc_id = document["doc_id"]
    with st.container(border=True, key=f"kb-{doc_id}"):
        st.text(f"{doc_id} · {document['title']}")
        labels = [
            category_name(document["category"]) if document["category"] else "",
            ", ".join(system_name(name) for name in document["services"]),
            ", ".join(document["error_codes"]),
        ]
        if any(labels):
            st.caption(label_safe(" · ".join(label for label in labels if label)))
        if not st.toggle("Show", key=f"kb-show-{doc_id}"):
            return
        response = api("GET", f"/kb-documents/{doc_id}")
        if response is None or response.status_code != 200:
            st.error(error_message(response, f"Could not load {doc_id}."))
            return
        full = response.json()
        document_text(full)
        if "Resolution" not in full["sections"]:
            st.caption("This document has no fix steps, so it cannot be updated here.")
        elif st.button("Update", key=f"kb-update-{doc_id}"):
            start, kept = from_document(full)
            st.session_state[WRITING_KEY] = {"replaces": doc_id, "start": start, "kept": kept}
            st.rerun()


def _write(writing: dict) -> None:
    """The form for a new document or a new version, which a file can fill in."""
    replaces = writing["replaces"]
    if st.button("All documents", type="tertiary", icon=":material/arrow_back:"):
        del st.session_state[WRITING_KEY]
        st.rerun()
    st.subheader(f"New version of {replaces}" if replaces else "New document", anchor=False)
    if replaces:
        st.caption(
            f"{replaces} stays in use until the new version is published. Older reports keep "
            "showing the text they used."
        )
    if writing["kept"]:
        st.caption(label_safe(f"Kept as they are: {', '.join(writing['kept'])}."))
    file = st.file_uploader(
        f"Fill in the form from a file: Markdown or text, up to {MAX_FILE_MB} MB",
        type=["md", "txt"],
        max_upload_size=MAX_FILE_MB,
    )
    start, key = writing["start"], "kb-document"
    if file is not None:
        try:
            start, notes = read_file(file.getvalue().decode("utf-8-sig"))
        except UnicodeDecodeError:
            st.error("This file is not UTF-8 text. Save it as UTF-8 and choose it again.")
            return
        key += f"-{file.file_id}"  # a new file starts a new form
        if notes:
            st.warning(label_safe(f"Not taken from the file: {'; '.join(notes)}."))
    body = draft_fields(key, start)
    if body is None:
        return
    response = api("POST", "/kb-documents", json=body | {"replaces_doc_id": replaces})
    if response is not None and response.status_code == 201:
        del st.session_state[WRITING_KEY]
        st.session_state[SAVED_KEY] = "Saved as a draft. A lead can approve it on Learned fixes."
        st.rerun()
    st.error(error_message(response, "The draft was not saved. Please try again."))
