# Design: paste logs into an incident

Status: approved by the owner on 2026-12-24 (step 1). Not in this step: uploading files (step 2, planned separately) and screenshots (left out, because personal data in an image cannot be masked).

## Why

An engineer often has the error in front of them, but the assistant reads only logs that an administrator imported. Pasting the text lets the analysis start at once.

## Approaches

| Option | Result |
|---|---|
| **A. Log lines marked with the incident (chosen)** | Every existing step can use them and reports can cite them as `log:<id>` |
| B. A separate table | Every log query would have to read two places |
| C. Show the text only to the model | Cannot be cited, and does nothing when the model is off |

## Behaviour

- **Only for that incident.** Every log tool leaves pasted lines out unless the run is about their incident. The incident comes from the run, never from the model's arguments. Whoever can open the incident can add, see and remove pastes; anyone else gets 404.
- **Two steps.** Check shows how the text was read and stores nothing. Save stores it, and the page then starts an analysis.
- **Masked before it is stored**, and again before a model call. Instruction-like text is hidden from the model as for any other log line.
- **Entries.** A line starts a new entry if it begins with a time, a level or a known error code. Other lines, such as a stack trace, belong to the entry above. If no line does, the whole text is one entry.
- **Time.** ISO, `2026/12/24`, `24/Dec/2026`, `Dec 24` and a clock time alone are read; a missing date or year is the one nearest to the report time. A time without a zone is read in the zone the person chose. With no usable time the entry gets the report time, its text starts with `[time assumed]`, and a person must review the report.
- **System.** The name in the line if the catalog knows it, else the owner of its error code, else the system the person chose.
- **Level.** As written; without one, ERROR if the line has a known code or words such as "failed" or "timeout", else INFO.
- **Outside the window.** The check warns about lines the analysis might not read.
- **Removing** leaves a paste out of later analyses. The lines stay, because older reports cite them. `rca-purge --imported-days` deletes them by the day they were pasted.
- **Limits.** 60,000 characters and 2,000 entries per paste (raised in step 2, below). The same text cannot be added twice to one incident.

## Changes that needed approval

- Migration 0014: table `app.pasted_logs` and column `app.log_events.paste_id`.
- `rca_app` may insert log lines (seven columns). It still cannot change or delete them.
- `POST /incidents/{id}/logs` and `DELETE /incidents/{id}/logs/{paste_id}`. `GET /incidents/{id}` also lists the pastes.

## Known limit

The demo sends log text to Gemini, so only made-up logs may be pasted there. The page says so but cannot check it. Real logs belong in the separate copy that `config/real.env` starts, with the model off.

## Step 2: files (approved and built 2026-12-24)

- The same box takes a CSV, JSON or text file, up to 2 MB and 10,000 lines. The page sends its text to the same address with `format` and, for CSV and JSON, `columns`.
- Columns are found by their usual names. If none looks like the message, the page asks.
- Rows that cannot be read are counted and left out; system names the catalog does not have are shown.
- Chosen against: sending screenshots to the model, because personal data in a picture cannot be hidden. A separate upload address, because everything after reading the text is the same.
