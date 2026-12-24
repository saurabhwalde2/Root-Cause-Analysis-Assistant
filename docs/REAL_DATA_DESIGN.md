# Design: real data from exported files, and approved fixes

Status: Part A (catalog, mapping, import) is built, 2026-12-19, and tried only with made-up exports. Part B is not built and needs its own approval.

## Goal

Replace the synthetic data with real logs, changes, incidents and runbooks, without rewriting the
analysis workflow. After a person confirms it, let the app run a fix from a pre-approved list.

- Version 1: data arrives as exported JSON or CSV files. Approved fixes are simulated.
- Later: a live log system feeds the same import, and a real executor replaces the simulated one.

Out of scope for version 1: live connectors, scheduled fetching, login and roles, real fix
execution, metrics as input, new root-cause categories.

The work has two parts. Part A comes first because Part B needs the real service names.

## Approaches considered

| Question | Options | Choice |
|---|---|---|
| Where do service names and error codes live? | (a) edit `taxonomy.py` per system, (b) a catalog file, (c) the database | **(b)**. Editing code per system is error-prone. `taxonomy.py` is a contracts module and may not import the database layer (RULES 1). |
| How do files get in? | (a) extend `rca-seed`, (b) a separate `rca-import` command, (c) upload in the UI | **(b)**. `rca-seed` empties the tables first. A UI upload needs login first. (Login exists since 2026-12-21; pasting log text or uploading a small log file into one incident is built, see `docs/superpowers/specs/2026-12-24-paste-logs-design.md`.) |
| Who decides which fix may run? | (a) the model, (b) the report's free-text steps, (c) a fixed list matched by code | **(c)**. Model output and log text are untrusted, so neither may choose an action. |

## Part A: real data from files

```
logs, changes, incidents (JSON/CSV)
  -> mapping file (column names, levels, time zone, error-code rules)
  -> validate -> mask -> skip duplicates -> PostgreSQL
  -> existing analysis workflow, unchanged
```

### A1. Catalog file

A TOML file holds the services and error codes, which `src/rca/taxonomy.py` reads at startup. Python's own
`tomllib` reads it, so there is no new dependency.

```toml
[[services]]
id = "payment-api"
tier = "core"                  # edge | core | data | external
owner_team = "team-payments"
depends_on = ["payments-db"]
emits_logs = true

[[error_codes]]
code = "PAYDB-1001"
service = "payment-api"
meaning = "no free database connection in time"
benign = false                 # true for normal background noise
points_to = "payments-db"      # optional: the dependency this error blames
```

- The demo's values are in `src/rca/catalogs/demo.toml`, the default.
- The environment variable `RCA_CATALOG` points to your own file. Docker mounts it read-only into
  every container that imports the taxonomy, the UI included.
- `ServiceId` stays an enum, built from the file at startup, so its callers do not change. The
  demo generator uses shop and IT names directly and works only with the demo catalog.
- Never delete or rename a service that has stored runs, because old runs could stop opening. Mark
  it as retired, so it stays readable but is no longer offered for new work.
- Startup fails with a clear message if a dependency or error code names an unknown service.
- Optional fields: `one_below = "kafka-broker"` places a service one hop below another whatever
  the calls say (the demo's `notification-service`), and `retired = true`.
- A service that no edge service leads to, such as a nightly job, is counted from the services
  nothing depends on.
- The app and the import refuse a database that holds services the catalog does not list.
- The solution prompt lists every service that is not retired, at about 9 tokens each. A catalog
  of 200 services would use about 1,800 of the 8,000 tokens a prompt may have.
- `config/examples/catalog.toml` is a working example. Files named `config/my_*` are git-ignored.
- Root-cause categories stay in code. A real cause outside the current list is reported as
  `UNKNOWN` and goes to human review.

### A2. Mapping file

Each export has its own column names. A mapping file translates them, so a new format needs no code.

```toml
[logs]
format = "csv"                 # csv | json | jsonl
timezone = "Asia/Kolkata"      # used only when a timestamp has no zone

[logs.columns]
ts = "timestamp"
service = "app_name"
level = "severity"
message = "msg"
correlation_id = "trace_id"
host = "hostname"
latency_ms = "duration"

[logs.levels]
WARNING = "WARN"
CRITICAL = "FATAL"

[logs.services]
"payment-api-prod" = "payment-api"

[[logs.code_rules]]            # used when the export has no usable code
contains = "connection pool exhausted"
code = "PAYDB-1001"
```

Required per log line: time, service, level, message. The rest is optional, but quality depends on it:

| Export has | Result |
|---|---|
| Trace IDs | Best: the app finds which service failed first in each request |
| Error codes only | Weaker: the service with the most coded errors is taken as the origin |
| Neither | **No origin service can be found**, so `code_rules` are needed |

Other fields: `delimiter` (csv), `time_format` (strptime) for times that are neither ISO 8601 nor
seconds since 1970, and `[logs.codes]`, which maps your own codes to catalog codes. A column name
with dots reaches into nested JSON. `latency_ms` must be in milliseconds. `source`, at the top of
the file, names the system: keep it the same for every import, because it is part of the keys that
stop duplicates. `config/examples/mapping.toml` shows every section.

Trace and span IDs are replaced by a keyed hash in the form the trace tool accepts
(`c-` and 12 characters), so lines of one request stay linked and the original is not stored.

Error codes must look like `ABC-1234` (2 to 6 capitals, 4 digits). The log tool, API, UI and masking
all expect this form. `code_rules` can map other codes to it; the original is kept in `attrs`.

`timezone` and `services` belong to one section: set them again under `[changes]` and `[incidents]`
if those files need them.

Changes use the five existing types: deploy, config, feature flag, key rotation, migration.

### A3. Import command

```powershell
docker compose --env-file .env --env-file config/real.env run --rm import --mapping config/my_mapping.toml --logs imports/logs.csv --changes imports/changes.jsonl --incidents imports/incidents.json --dry-run
```

The whole sequence, from an empty database, is in README section 8.

1. The dry run comes first. It shows rows read, accepted and rejected, the reasons, unknown service names and
   mask counts. For logs it also shows the time range, the share of error lines with a trace ID and
   with an error code, and the share of lines with a response time. It writes nothing to the
   database.
2. A load is all or nothing. The logs, changes and incidents of one command load in one transaction. If
   more than 5 % of a file's rows are rejected, none of them is loaded. Runbooks load after them.
3. An import only adds. Existing incidents, their status, runs and reviews are not touched.
4. An import is safe to repeat. Each line gets a key: the export's event ID, or else a keyed hash of the line
   plus its occurrence number in the file. Known keys are skipped.
5. The output holds no raw data. Rejections show the row number and reason, never the row's text.
   Unknown service names are listed, masked, because you need them to fix the mapping.
6. Stored rows are not updated later. A change or ticket already stored keeps its first version, even if a later
   export has a newer one.

A change keeps its ID if it looks like `CHG-311`; any other ID becomes a fixed number, because
reports cite changes in that form. The original is kept, masked, in `details`.

Incident IDs stay `INC-` plus 4 to 6 digits. The import continues after the last imported
ticket (from `INC-1001` the first time) and skips numbers already in use. At `INC-999999` it goes
back to unused lower numbers. The original ticket ID is kept in `external_ref`, which also prevents
importing a ticket twice.

**How much to export:** for each incident, at least 8 hours before the report time and 1 hour
after. The analysis can look back about 6 hours and compares that with the 2 hours before it.
Include normal INFO lines: they define normal speed.

Database change, migration `0006`:
- new table `app.imports`: file hash, source, counts, time
- `app.log_events`: `import_id` and a unique `source_key`
- `app.incidents`: a unique `external_ref`

Agents cannot read the new log columns, because grants on that table list each column. The import
runs as `rca_owner`, like the seed job.

### A4. Knowledge base

Real runbooks, postmortems and known issues use the existing Markdown layout: a header with
`doc_id`, `doc_type`, `title`, `services`, `error_codes` and `category`, then `##` sections. A
"Resolution" section gives the best fix steps. Number the steps, and put each label on its own line
without a bullet (a hyphen before a label would show up in the report):

```
1. Roll back the configuration release.
   Where: payment-api, the deployment settings
   How: set DB_POOL_MAX back to 50 and restart payment-api
   Check: PAYDB-1001 stops within five minutes
```

`rca-import --kb <folder>` reuses the current ingestion. That code removes documents missing from
the folder, so the command needs the full folder, refuses an empty one, and shows planned removals
in the dry run.

### A5. Privacy and safety

- Real data has a separate database, in its own Docker project: `config/real.env` names it
  `rca-real`, so it has its own volume and never mixes with the demo. Both use the same ports, so
  run one at a time. The demo loader refuses a database that holds imported data.
- Masking has gaps to test on real logs. It covers emails, secrets, cards, Indian and US phone
  numbers and most IP addresses. It does not cover people's names, employee IDs or your own formats. The import also masks `host`, which the demo loader does not.
- Run without the model first. `config/real.env` sets `LLM_ENABLED=false` and blanks the
  Gemini key, so reports are evidence-only. Change that only after a person has checked masked samples and your organisation has
  approved sending this data to Google.
- Keep exports out of the repository (an ignored folder is added to `.gitignore`), and agree how long imported logs are kept. `rca-purge --imported-days N` deletes older rows; backups and export files have to be deleted by hand.

### A6. Limits to check with real volume

- Agents' queries stop after 5 seconds. With 400,000 made-up lines an hour, the slowest query took
  0.8 s for 40 minutes and 4.7 s for the longest look-back of 6 hours. If a look-back runs out of
  time, the last window that could be read is used and the report goes to review.
- At most 40 error groups are read and 15 of them used, the earliest and the loudest. Leaving any
  out sends the run to review. 2,000 distinct messages are scanned for injected
  instructions. Real messages often contain unique IDs, so a busy window can pass 2,000 and leave
  some unscanned. Passing it now sends the run to review; how often that happens on real data still
  has to be measured.

### A7. Measuring quality

The current scores describe synthetic data and say nothing about real incidents. Use 50 to 100 past
incidents with a confirmed cause. Load the labels into the `eval` schema only, and hold back part of
them for a final test. Leave their own postmortems out of the knowledge base during evaluation, or
the answer is given away.

## Part B: approved fixes

```
diagnosis -> person approves or corrects it -> matching approved fixes are shown
  -> person confirms one fix -> simulated run -> result saved
  -> engineer checks recovery and marks the incident fixed
```

### B1. Fix list

Approved fixes live in the catalog file and change only through a reviewed edit.

```toml
[[fix_actions]]
id = "restart-payment-api"
title = "Restart payment-api"
categories = ["DB_POOL_EXHAUSTION", "MEMORY_LEAK_OOM"]
service = "payment-api"
risk = "low"
check = "Error rate back to normal within 5 minutes"
undo = ""                      # empty: cannot be undone, and the screen says so
```

### B2. When a fix is offered

All of these must be true, checked by the server when the list is shown and again when it runs:

- the run is complete and is the incident's latest
- its latest review is "approved" or "corrected", made by a person
- the cause and service match the list, using the corrected values if there are any
- the cause is not `UNKNOWN` and the incident is not already fixed
- no other fix is running for that incident
- the confirmation is less than 15 minutes old and has not been used; it covers one fix on one service

### B3. Running it

| Piece | Design |
|---|---|
| Setting | `FIX_EXECUTION_MODE`: `off` (default) or `simulated` |
| Executor | One function: approved action in, result out. It never receives log text, report text or a command |
| API | `GET /runs/{id}/fix-actions`, `POST /runs/{id}/fix-executions`, `POST /fix-executions/{id}/undo` |
| Table | `app.fix_executions` (a new migration): action as approved, mode, who, when, status, result, undone execution |
| Statuses | `running`, `succeeded`, `failed`, `unknown` |
| Double clicks | The request carries a unique key; a repeat returns the first result |
| Timeout | Marked `unknown` and never retried automatically. A person checks first |

A successful run does **not** mark the incident fixed. The engineer still confirms recovery.

```
+------------------------------------------------------+
| Approved fix                             SIMULATED   |
| Restart payment-api                      Risk: low   |
| Check: error rate back to normal within 5 minutes    |
| Undo:  not possible                                  |
| [ ] I want to run this fix on payment-api            |
|                                  [ Run simulation ]  |
+------------------------------------------------------+
```

The fix runs outside LangGraph. The agents, their tools, the call limits and the review step do not
change, and no agent can reach the executor.

### B4. Before any real execution

A second approver for risky fixes, restricted credentials for the automation tool,
a live health check, an emergency off switch, and a security review. Login and roles exist since
2026-12-21, so a review records the account that made it.

## Later: a live log system

A connector would fetch records from Splunk, Elastic, Datadog or similar and pass them to the same
validate, mask and store steps. It adds credentials, scheduling, rate limits and a saved position.
The analysis workflow does not change.

## What changes in the project

| Area | Files |
|---|---|
| Catalog | `src/rca/taxonomy.py`, new `src/rca/catalogs/demo.toml` |
| Import | new `src/rca/importing/`, `pyproject.toml` (command), `tests/unit/test_layers.py` |
| Database | migration `0006`, and a new one for Part B, `db/init/02_schema.sql`, `db/init/03_grants.sql` |
| Fixes | `src/rca/services/`, `src/rca/api/routes.py`, `src/rca/schemas/`, `src/rca/db/repositories.py`, a new UI panel |
| Settings | `config/rca.env`, `.env.example`, `docker-compose.yml` |
| Documents | RULES 12, REQUIREMENTS, ARCHITECTURE, SECURITY, AGENTS, CLAUDE, DATA_DICTIONARY, TASK |

RULES 12 ("the assistant never executes a fix") stays true for Part A. For Part B it would read:
"No agent or model can execute a fix. The app may run a pre-approved action after a person confirms it."

## Build order

| Step | Done when |
|---|---|
| 1. Catalog file | Existing tests pass with the demo catalog, and the model's tool schema is identical |
| 2. Import | A sample CSV and JSON load, a repeat adds nothing, a bad file loads nothing |
| 3. Trial on real exports, no model | Masked samples checked by a person; volume limits measured (the limits to decide by are below) |
| 4. Model on, evaluation | Scores reported on held-back real incidents |
| 5. Simulated fixes | Every rule in B2 has a test that refuses the action; double click runs once |

Each step can be used without the next. Step 3 is the decision point: if real logs lack trace IDs and
usable codes, improve the export before going on.

Suggested limits for going past step 3, on 5 to 10 past incidents with a confirmed cause. They can
show problems; they are too few to prove accuracy.

| Check | Go on if | Otherwise |
|---|---|---|
| Private values in about 50 masked lines, read by a person | None | Fix the masking and reload |
| Error lines with a trace ID | At least 70 % | Improve the export |
| Error lines with an error code | At least 70 % | Add mapping rules |
| Right service named, model off | At least 6 in 10 | Find out why before using the model |
| Runs that fail or time out | None | Tune the queries |

**Rollback:** unset `RCA_CATALOG` to return to the demo, set `FIX_EXECUTION_MODE=off` to remove
fixes, and stop the `rca-real` project. The migrations only add tables and columns, so older code
keeps working with them in place.

## Needed from you

1. Approval of this design, including the new command, environment variables, API routes and
   database changes. Part B also needs the change to RULES 12.
2. A small sample export (about 100 lines per file, with personal data removed) to write the mapping.
3. The service list with dependencies and owning teams.
4. Permission from your organisation before real logs go to Gemini (needed at step 4, not before).
