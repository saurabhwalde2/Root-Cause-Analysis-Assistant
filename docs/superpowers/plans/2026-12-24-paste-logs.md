# Paste logs: build steps

Design: [2026-12-24-paste-logs-design.md](../specs/2026-12-24-paste-logs-design.md). Built in one session, tests first. No commit without the owner's word.

- [x] **1. Database.** `db/migrations/0014_pasted_logs.sql`, the same in `db/init/02_schema.sql` and `03_grants.sql`. Test: `test_db_roles.py` (the API role can add a line but not change or delete one; the tools' role cannot read who pasted).
- [x] **2. Reader.** `services/pasted_logs.py`: `read_paste(text, incident, service, zone, secret) -> Paste`. Pure, no I/O. Test: `tests/unit/test_pasted_logs.py`.
- [x] **3. Log tools.** `paste_ids` on `get_error_summary`, `query_logs`, `get_failing_spans`, empty by default, filled by `ToolRunner` from `RCAState.paste_ids`. Test: another incident's run never sees the lines.
- [x] **4. Service and API.** `add_logs`, `remove_logs`; review reason when a paste had entries without a time. Test: `tests/integration/test_pasted_logs_db.py`, end to end.
- [x] **5. Page.** `ui/paste_view.py`, above the Analyze button. Test: `test_ui_app.py`.
- [x] **6. Clean-up.** `rca-purge` rule. Test: `test_purge_db.py`.
- [x] **7. Checks.** All host tests, Ruff, mypy, and a try in the browser against the test database.
- [x] **8. Docs.** README, DESIGN, SECURITY, DATA_DICTIONARY, USER_GUIDE, TEST_PLAN, TASK.

Cases most likely to go wrong, each with a test: a clock time alone just after midnight; a stack trace; a name in the message that is not the sender; text with no time at all; the same text pasted twice.
