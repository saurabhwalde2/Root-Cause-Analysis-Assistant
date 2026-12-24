"""Logs added to an incident, pasted or from a file: check how they were read, save, remove."""

from collections.abc import Callable
from pathlib import PurePath

import streamlit as st

from rca.taxonomy import active_services
from rca.ui.api_client import api, error_message
from rca.ui.incident import ANALYZE_NOW
from rca.ui.team_view import SAVED_KEY
from rca.ui.text import (
    ZONE,
    ZONE_LABEL,
    clock,
    label_safe,
    local_time,
    plural,
    short_time,
    system_name,
)

SERVICES = [service.value for service in active_services()]
ZONES = {ZONE.key: ZONE_LABEL, "UTC": "UTC"}
MAX_CHARS = 60_000  # as the API allows
CHECKED = "paste_checked"  # (incident, what was sent, the API's answer)
MAX_FILE_MB = 2
FORMATS = {  # by the end of the file's name
    ".csv": "csv",
    ".tsv": "csv",
    ".json": "json",
    ".jsonl": "json",
    ".ndjson": "json",
    ".log": "text",
    ".txt": "text",
}
WAITING = "paste_waiting"  # (incident, logs) given with a new incident and not saved yet
CHECK_NOW = "paste_check_now"  # the incident whose waiting logs to check without a click
COLUMNS = "paste_columns"  # (a file's text, its column names, the ones in use)
FIELDS = {  # what a file's columns can hold, in the page's words
    "message": "Message",
    "time": "Time",
    "level": "Level",
    "service": "System",
    "error_code": "Error code",
    "trace": "Request or trace ID",
}


def log_fields(key: str) -> dict | None:
    """Fields for log text or a file; returns what was given, or None.

    `both` in the answer says the text is ignored because there is a file too.
    """
    text = st.text_area("Log or error text", key=f"{key}-text", max_chars=MAX_CHARS)
    file = st.file_uploader(
        f"Or a log file: CSV, JSON or text, up to {MAX_FILE_MB} MB and 10,000 lines",
        type=[ending[1:] for ending in FORMATS],
        max_upload_size=MAX_FILE_MB,
        key=f"{key}-file",
    )
    if file is not None:
        return {
            "text": _decoded(file.getvalue()),
            "format": FORMATS[PurePath(file.name).suffix.lower()],
            "name": file.name,
            "id": file.file_id,
            "both": bool(text.strip()),
        }
    if not text.strip():
        return None
    return {"text": text, "format": "text", "name": "the pasted text", "id": "", "both": False}


def keep_for(incident_id: str, logs: dict) -> None:
    """Show these logs, already checked, when the new incident opens. Nothing is saved yet."""
    st.session_state[WAITING] = (incident_id, logs)
    st.session_state[CHECK_NOW] = incident_id


def waiting_for() -> str | None:
    """The new incident whose logs were given but neither saved nor dropped yet."""
    return st.session_state.get(WAITING, (None, None))[0]


def drop_waiting() -> None:
    """Forget the logs that were given with a new incident and not saved."""
    st.session_state.pop(WAITING, None)


def _waiting(incident_id: str) -> dict | None:
    """The logs given with this incident when it was added, until they are saved or dropped."""
    kept_for, logs = st.session_state.get(WAITING, (None, None))
    return logs if kept_for == incident_id else None


def render(incident: dict, saved: Callable[[], None]) -> None:
    """The form for this incident's logs.

    `incident` is as GET /incidents/{id} returns it. `saved` is called once lines are saved; the
    incident's page then analyzes it.
    """
    _form(incident, saved)


def added(incident: dict) -> None:
    """The logs people gave with this incident, each with a way to take it out; nothing if none."""
    pastes = incident.get("pasted_logs", [])
    if not pastes:
        return
    with st.expander("Logs added by hand"):
        for paste in pastes:
            _added(incident["incident_id"], paste)


def _added(incident_id: str, paste: dict) -> None:
    """One text already added. Taking it out asks first, as the pages cannot add it back."""
    with st.container(horizontal=True, vertical_alignment="center"):
        st.text(
            f"{plural(paste['lines'], 'line')} added by {paste['pasted_by']} "
            f"on {short_time(paste['pasted_at'])}",
            width="stretch",
        )
        with st.popover("Remove"):
            st.text(
                "Later analyses will leave these lines out. Reports already made do not change. "
                "You cannot add the lines again."
            )
            if st.button("Remove these lines", key=f"paste-remove-{paste['paste_id']}"):
                response = api("DELETE", f"/incidents/{incident_id}/logs/{paste['paste_id']}")
                if response is None or response.status_code != 204:
                    st.error(error_message(response, "Could not remove the lines."))
                    return
                st.session_state[SAVED_KEY] = "Lines removed. Analyze again to leave them out."
                st.rerun()


def _form(incident: dict, saved: Callable[[], None]) -> None:
    """The text and how to read it, then what was found, then the button that saves it."""
    incident_id = incident["incident_id"]
    # New keys after a save or a cancel, so Streamlit forgets the old text.
    form = f"{incident_id}-{st.session_state.setdefault('paste_form', 0)}"
    logs = _waiting(incident_id)
    if logs is None:
        st.caption(
            "Paste log lines or an error message, or choose a log file. They count for this "
            "incident only, and private details are hidden before they are saved. Use made-up logs "
            "only: real ones belong in the separate copy for real data, where the AI model is off."
        )
        logs = log_fields(f"paste-{form}")
        if logs is not None and logs["both"]:
            st.warning("The file is used, not the text above. Take one of them out.")
    else:
        name, other = st.columns([5, 1], vertical_alignment="center")
        name.text(f"Given with the new incident: {logs['name']}. Not saved yet.")
        if other.button(
            "Replace", key=f"paste-replace-{form}", help="Drops these lines so you can add others."
        ):
            _start_over()
            st.rerun()
    text = logs["text"] if logs else ""
    file_format = logs["format"] if logs else "text"
    affected = [name for name in incident["affected_services"] if name in SERVICES]
    left, right = st.columns(2)
    service = left.selectbox(
        "System, for lines that do not name one",
        SERVICES,
        index=SERVICES.index(affected[0]) if affected else None,
        format_func=system_name,
        placeholder="Choose a system",
        key=f"paste-service-{form}",
    )
    zone = right.selectbox(
        "Time zone, for times without one",
        list(ZONES),
        format_func=ZONES.get,
        key=f"paste-zone-{form}",
    )
    body = {"text": text, "service": service, "timezone": zone, "format": file_format}
    known = st.session_state.get(COLUMNS)
    if logs and known is not None and known[0] == text and file_format != "text":
        body["columns"] = _choose_columns(f"{form}-{logs['id']}", known[1], known[2])
    pressed = st.button("Check", key=f"paste-check-{form}")
    if st.session_state.get(CHECK_NOW) == incident_id:
        del st.session_state[CHECK_NOW]
        pressed = True
    if pressed:
        st.session_state.pop(CHECKED, None)
        if not text.strip():
            st.error("Paste some text or choose a file first.")
            return
        if service is None:
            st.warning("Choose a system for lines that do not name one, then press Check.")
            return
        response = api("POST", f"/incidents/{incident_id}/logs", json=body)
        if response is None or response.status_code != 200:
            st.error(error_message(response, "Could not read the text."))
            return
        found = response.json()
        if file_format != "text":
            body = body | {"columns": found["columns"]}
            st.session_state[COLUMNS] = (text, found["column_names"], found["columns"])
        st.session_state[CHECKED] = (incident_id, body, found)
        st.rerun()  # so that a file's columns are offered above the button
    checked = st.session_state.get(CHECKED)
    if checked is None or checked[:2] != (incident_id, body):
        return  # nothing checked yet, or the text or a choice changed since
    if not checked[2]["lines"]:
        st.warning("Choose the column that holds the message, then press Check again.")
        return
    _found(checked[2])
    if st.button("Save and analyze", type="primary", key=f"paste-save-{form}"):
        response = api("POST", f"/incidents/{incident_id}/logs", json=body | {"save": True})
        if response is None or response.status_code != 200:
            st.error(error_message(response, "Could not save the lines."))
            return
        st.session_state[ANALYZE_NOW] = incident_id
        _start_over()
        saved()


def _decoded(data: bytes) -> str:
    """A file's text. Windows programs also write UTF-16, which starts with a mark."""
    encoding = "utf-16" if data[:2] in (b"\xff\xfe", b"\xfe\xff") else "utf-8-sig"
    return data.decode(encoding, errors="replace")


def _choose_columns(form: str, names: list[str], used: dict[str, str]) -> dict[str, str]:
    """Which column of the file holds what, starting from what the app found itself."""
    st.caption("Columns of the file. Change one if it is wrong, then press Check again.")
    chosen = {}
    places = st.columns(3)
    for number, (name, label) in enumerate(FIELDS.items()):
        column = places[number % 3].selectbox(
            label,
            names,
            index=names.index(used[name]) if name in used else None,
            placeholder="Not in the file",
            key=f"paste-column-{name}-{form}",
        )
        if column is not None:
            chosen[name] = column
    return chosen


def _start_over() -> None:
    """Empty the form."""
    st.session_state.pop(WAITING, None)
    st.session_state.pop(CHECKED, None)
    st.session_state.pop(COLUMNS, None)
    st.session_state["paste_form"] += 1


def _found(found: dict) -> None:
    """What was read from the text, with a warning for what the analysis may not use."""
    st.text(
        f"{plural(found['lines'], 'line')} read, {plural(found['masked'], 'private value')} hidden."
    )
    if found["skipped"]:
        st.warning(
            f"{plural(found['skipped'], 'row')} of the file could not be read and will be left out."
        )
    if found["unknown_systems"]:
        names = label_safe(", ".join(found["unknown_systems"]))
        st.warning(
            f"The app does not know these systems: {names}. Their lines "
            "are counted under the owner of the error code, or the system you chose."
        )
    if found["without_time"]:
        st.warning(
            f"{plural(found['without_time'], 'line')} had no time that could be read. The time "
            "the incident was reported is used, and a person will need to check the report."
        )
    if found["outside_window"]:
        st.warning(
            f"{plural(found['outside_window'], 'line')} not from "
            f"{label_safe(clock(found['window_start']))} to "
            f"{label_safe(clock(found['window_end']))} {ZONE_LABEL}, around the time of the "
            "report. The analysis reads all lines you add, but a person will need to check the "
            "report. If the times look wrong, change the time zone."
        )
    st.dataframe(
        [
            {
                "Time": local_time(line["ts"]),
                "System": system_name(line["service"]),
                "Level": line["level"],
                "Code": line["error_code"] or "",
                "Text": line["message"],
            }
            for line in found["preview"]
        ],
        hide_index=True,
        width="stretch",
    )
    if found["lines"] > len(found["preview"]):
        st.caption(f"Only the first {len(found['preview'])} lines are shown; all are saved.")
