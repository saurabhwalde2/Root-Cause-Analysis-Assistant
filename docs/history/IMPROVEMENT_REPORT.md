# RCA Assistant: improvement report

Review date: 2026-12-01. Scope: the whole repository at commit `97718da` plus local edits.

This report lists the weak spots in the RCA Assistant and what to do about each, in plain
language. It was produced from three read-only passes over the code (API, database and
security; agents, LLM and retrieval; tests, evaluation and docs), with the most important
findings checked line by line in the source. Every item gives a file reference. Paths are
relative to `src/rca/` unless they start with a top-level folder or file name.

Severity:

- **High**: a real user or attacker could cause harm, or the project's main claim is not proven.
- **Medium**: wrong results or broken behaviour in some cases.
- **Low**: polish, or needed only before a shared deployment.

Items marked "needs approval" change a schema, grant, dependency or stored data, and must be
agreed before anyone edits them (CLAUDE.md, change safety).

---

## 1. The big picture (read this first)

The engineering is careful: layers are enforced by tests, SQL is parameterised everywhere,
database roles are split, every LLM call is budgeted, and there is a deterministic fallback.
The weak spots are not in code quality. They are in **what the project can prove** and in
**what happens outside the happy path**.

1. **The model does not yet beat the no-LLM baseline.** *(Update 2026-12-01: a second test run puts
   it ahead on fix coverage, 0.88 against 0.83 under the same rule. Top-1 still ties at 17/17.)* On the frozen test split the
   deterministic path ties on top-1 (17/17) and origin (25/25), and *wins* on fix coverage
   (0.83 vs 0.57). On dev the baseline gets 15/15. Spec §8.2 is not met (`EVALUATION.md:129`,
   `TASK.md:168`). A manager will ask "why do we need the LLM?" and the numbers don't answer it yet.
2. **The test data is too easy and too close to the knowledge base.** Incidents and KB docs
   come from the same 14 scenario templates (`data_gen/scenarios.py:483-491`). The fix labels
   reuse the KB wording on purpose (`data_gen/kb_resolutions.py:12-13`, `data_gen/planner.py:398`).
   There are 2 titles and 2 symptoms per scenario, and the 6 unknown incidents alternate
   between 2 scenarios. So a perfect score mostly shows that the system can look up its own
   templates.
3. **The sample is tiny.** The test split has 25 incidents, with only 4 unknown and 4 ambiguous.
   The latest LLM dev run has 5 incidents on an uncommitted tree. One case moves a rate by 4–20
   points.
4. **Confidence is the model's own guess, only capped downward.** `final = min(model, caps)`
   (`agents/solution.py:239-242`). Confidence takes two values in practice: 0.95 for every named
   cause and 0.50 for abstentions. Ambiguous incidents come back at 0.95, and two of them
   (INC-2470, INC-2825) still skip review. Because it only ever takes those two values, there
   is no way to tell whether it is calibrated.
5. **It only understands the world it was built for.** The 10 services, 12 root-cause
   categories and the dependency map are fixed enums in `taxonomy.py`. Correlation silently
   drops any log from a service not in the enum (`agents/correlation.py:62`), and it needs a
   `correlation_id` on every line. Real logs often lack trace IDs and always have more
   services.

6. **Two confirmed bugs in the workflow.** The expanded knowledge search is overwritten
   before the solution sees it (§2.7). A report with unsupported claims can finish with no
   review when the run is out of LLM calls (§2.8).

**If only six things get fixed, make it these:**
- the two bugs (§2.7, §2.8)
- a harder, independent evaluation set (§2.1)
- a confidence score built from evidence (§2.2)
- one review per run plus a run lock and a queue-aware deadline (§3.2, §3.3)
- the masking gaps (§4.1)

---

## 2. Accuracy and trust in the answer

### 2.1 Evaluation does not prove the model adds value — High
- **Problem:** see points 1–3 above.
- **Fix:**
  - Build a second, *independent* eval set: write about 20 incidents by hand, or have a
    different person write them, with log wording, titles and fix phrasing that are **not**
    produced by the generator.
  - Add noise to the logs: missing `correlation_id` on 30 % of lines, renamed services, clock
    skew, duplicate lines, unrelated errors.
  - Add cases where the KB has no matching doc, and cases where two KB docs both fit.
  - Report the LLM result against the baseline on that set.
  - Re-run the frozen test split once after the Resolution-section fix (`TASK.md:168`), as
    already planned.
- **Done when:** the full system beats the baseline on the independent set, or the report
  says plainly that it doesn't and why.

### 2.2 Confidence score is not trustworthy — High
- **Problem:** the confidence is the model's self-report, clamped by a few caps
  (`agents/solution.py:61,239`). It is 0.95 almost always.
- **Fix:** compute confidence from signals the code can check, and use the model's number as
  only one input. Signals:
  - `origin_share` from correlation
  - the gap between the top two hypotheses
  - KB relevance score and whether the error code matched exactly
  - how many evidence lines support the cause
  - whether the verifier flagged anything
  - whether a competing change event exists

  Fit the weights on dev with a simple logistic model, then report ECE and the Brier score on
  test (today there is only a bucket table, `eval/report.py`).
- **Done when:** confidence spreads across buckets, and the ambiguous cases fall below 0.60
  and go to review.

### 2.3 Ambiguous incidents skip review — Medium
- **Problem:** INC-2470 and INC-2825 show no second signal, so the competing-evidence trigger
  misses them (`TASK.md:172`). The trigger was also designed after looking at the test split
  (`TASK.md:149,199`), which leaks test knowledge into the design.
- **Fix:** have the solution step return its runner-up hypothesis with a score. Require review
  when the two are close. Re-tune only on dev, and re-test once.

### 2.4 Closed world: fixed services, categories and topology — Medium
- **Problem:** `ServiceId` and `RootCauseCategory` are enums. `parse_service` returns `None`
  for unknown names, and correlation then skips those spans (`agents/correlation.py:62`). The
  dependency graph is hard-coded in `taxonomy.py`. A new service, or a failure type outside the
  12 categories, is either dropped or forced into `UNKNOWN`.
- **Fix:**
  - Load services and dependencies from a table (`app.services` already exists) instead of the enum.
  - Count and report "spans from unknown services" instead of dropping them silently.
  - Allow a free-text "other cause" next to the category.

### 2.5 Correlation relies on perfect tracing — Medium
- **Problem:** the origin comes from the earliest failing span per `correlation_id`
  (`agents/correlation.py:60-73`), and blame-following uses an English regex,
  `"call to|upstream|downstream call to"` (line 38), that matches the synthetic wording.
- **Fix:**
  - Add a fallback for logs without trace IDs: the earliest error per service in the window,
    weighted by dependency depth.
  - Make the blame phrases configurable.
  - Add tests with 0 %, 50 % and 100 % trace coverage.

### 2.6 Fix steps are judged by keyword match — Low
- **Problem:** fix coverage counts exact keywords, so paraphrases count as misses
  (`EVALUATION.md`). The LLM judge disagreed with the hand check on 3 of 5 cases.
- **Fix:** keep the keyword metric, but add a small hand-labelled set (yes/no per action) and
  report agreement between the judge and that set.

### 2.7 Bug: the expanded search result is thrown away — High (confirmed)
- **Status: fixed 2026-12-01.** `expand_search` now goes straight to `solution`. Keeping the
  expanded hits showed that the words the expansion adds can lift an unrelated document over
  τ (the dev unknowns stopped abstaining), so the expanded search now counts as relevant only
  on an exact error-code match. Tests: `test_error_matrix.py`, `test_agents.py`.
- **Problem:** the graph edge `expand_search → knowledge_search` (`orchestration/graph.py:80`)
  sends the run back to `knowledge_search_node`. That node calls `knowledge_search.run(...)`
  with the *original* inputs (`orchestration/nodes.py:157`) and overwrites `state.knowledge`.
  The search-attempt count is now used up, so routing goes to `solution` with the first,
  unexpanded result. The LLM call spent on the query rewrite is wasted, and the "possibly new
  issue" path never benefits from the expansion.
- **Fix:** route `expand_search` straight to the same decision as after the first search:
  replace `graph.add_edge("expand_search", "knowledge_search")` with a conditional edge that
  uses `route_after_search`. Or route it straight to `solution`. Add a graph test that checks
  the expanded hits reach the solution.

### 2.8 Bug: unsupported claims can go out with no review — High (confirmed)
- **Status: fixed 2026-12-01.** The verifier node turns a "revise" that the run cannot afford
  into `needs_human`, which applies the 0.4 cap and sends the run to review. Test:
  `test_error_matrix.py`.
- **Problem:**
  - The verifier says "revise" whenever `regenerations_left > 0` (`agents/verifier.py:85`).
    `regenerations_left` counts only regenerations, not LLM calls left (`orchestration/nodes.py:227`).
  - Routing regenerates only if `calls_left >= 1` (`orchestration/routing.py:212`).
  - When the verifier itself used the last call (the usual case: 2 log + 1 expand + 1 solution
    + 1 verifier = 5), the run cannot regenerate. `review_reasons` reacts only to
    "needs_human" (`orchestration/routing.py:148`), and the 0.4 cap applies only to "needs_human" (agents/verifier.py:219).
  - So a report the verifier found unsupported claims in can finish as `completed` at 0.95
    with no review.
- **Fix:**
  - Pass `can_regenerate = regenerations_left > 0 and calls_left >= 1` into the verifier, so it
    says "needs_human" when it cannot regenerate.
  - Also add `verdict == "revise"` as a review reason, as a safety net.
  - Add a routing test for the out-of-calls case.

### 2.9 The model can overrule correlation silently — Medium
- **Problem:** the report's origin comes from the model (`agents/solution.py:189`). Nothing
  compares it with `correlation.origin_service`.
- **Fix:** when the two disagree, add a review reason ("model origin differs from correlation")
  and keep both in the report.

### 2.10 Confidence cap equals the review threshold — Medium
- **Status: fixed 2026-12-01.** Both 0.6 values were kept. A new review reason, "no single
  origin", fires for a named category when the pattern is `unclear` or
  `multiple_independent`. Test: `test_routing.py`.
- **Problem:** `CAP_UNCLEAR_PATTERN = 0.6` (`agents/solution.py:23`), and review triggers on
  `confidence < 0.6` (`orchestration/routing.py:144`). So an "unclear" or "multiple independent" pattern, capped
  at exactly 0.6, never goes to review on confidence.
- **Fix:** set the cap to 0.55, or make the review check `<=`. Move the cap to `config/rca.env`
  (RULES 18).

### 2.11 One unknown service name crashes a run — Medium
- **Status: fixed 2026-12-01.** Latency rows use the same `parse_service` filter as
  clusters. Test: `test_agents.py`.
- **Problem:** cluster rows filter out unknown services (`agents/log_analysis.py:82`), but the
  latency rows call `ServiceId(row.service)` with no filter (line 57). A log line from any
  service outside the enum raises `ValueError` and fails `log_analysis`, which is a critical node.
- **Fix:** use the same `parse_service(...) is not None` filter, and add a unit test with an
  unknown service.

### 2.12 Missing logs shift the blame to the caller — Medium
- **Problem:** blame moves to a dependency only if that dependency shows `untraced_signals > 0`
  (`agents/correlation.py:135`). If a service stopped logging entirely (crashed, network cut),
  its caller is named as the origin. Nothing detects "this service went silent".
- **Fix:** compare each service's log rate in the window with its baseline. A drop to near zero
  is itself a signal and a blame target.

### 2.13 Partial degradation is hidden from the engineer — Medium
- **Problem:** the report shows "deterministic" only when the whole run fell back. These are
  visible only in step notes:
  - log analysis skipped the model
  - the grounding check failed (`agents/verifier.py:119-131` then returns "ok" with no LLM check)
  - the query rewrite failed
  - the fallback model was used
- **Fix:** add a `degraded: list[str]` to the report and show it as a chip in the UI. Make
  "grounding check did not run" a review reason.

### 2.14 Other agent and LLM items — Low/Medium
- **Deadline vs Retry-After:** the backoff sleep is not capped by the run deadline
  (`llm/gateway.py:382-383`). Cap it at `deadline_at - now`.
- **Rate limit is per process:** the token bucket (`llm/gateway.py:204`) and `_live` set
  (`services/rca_service.py:48`) are per process. With more than one uvicorn worker, the RPM
  is multiplied, and one worker can mark another worker's live run as an orphan. Keep a single
  worker (document it), or move both to Postgres.
- **Cache freezes one answer forever:** the cache key uses the requested model, but the answer
  may have come from the fallback model (`llm/gateway.py:267` vs 296). There is no TTL, so eval
  re-runs replay old answers. Key on the model that actually answered, add a TTL, and
  turn the cache off for evals by default.
- **Token estimate:** 3.5 characters per token (`llm/gateway.py:54`) undercounts ID-heavy log
  text. Use the SDK's `count_tokens` once per prompt, or a safer ratio of 3.0.
- **Error-summary SQL cuts before filtering:** `ORDER BY min(ts) LIMIT 40` runs before benign
  and unknown-service filtering (`tools/log_tools.py:117-118`), so a large origin cluster that
  starts later can be dropped. Filter in SQL first.
- **`get_deploy_events` has no LIMIT** (`tools/log_tools.py:257-263`). Add one.
- **Long Resolution sections lose steps:** `get_kb_doc` keeps only the first chunk per section
  (`tools/kb_tools.py:56`). Join all chunks of the section.
- **Re-embedding:** ingest skips docs with an unchanged hash even after the embedding model
  changes (`rag/ingest.py:44`). Put the model name in the hash.
- **Retrieval tuning:** the code boost (0.02) is about 60 % of the maximum RRF score, so it
  dominates the ranking. The relevance cosine of 0.80 is not calibrated. Tune both on dev and
  log the tuning run.
- **Critical nodes fail on one DB blip:** one transient DB error in `knowledge_search`,
  `error_correlation` or `verifier` fails the whole run. Retry once with Tenacity before failing.
- **Crashed runs are never resumed:** checkpoints exist, but crashed runs are only marked failed.
  Offer "resume" for runs with a checkpoint.
- **Window is fixed at −30/+10 min** (`agents/intake.py:14`), with a 30-minute change
  lookback, so slow-burn failures are missed. **Done 2026-12-19:** it looks back up to 6 hours
  when errors are already under way at the window's start. Older faults are flagged for review.
- **Hard-coded formats:** the error-code regex `^[A-Z]{2,6}-\d{4}$` (`schemas/tools.py:44`),
  the trace-ID format `^c-[0-9a-f]{12}$` (line 51), and the change `details` keys
  (`agents/change.py:65-70`) all match the generator only. Make them configurable before a
  real-log pilot.

---

## 3. API, runs and reviews

### 3.1 No authentication, and the reviewer is always "local-user" — High
- **Problem:**
  - Every route is open (`api/routes.py:47-89`).
  - The reviewer name is hard-coded (`api/routes.py:82`), so the audit trail says nothing
    about *who* approved a diagnosis. Today only the bind to 127.0.0.1 protects it.
  - There is also no Host-header check, so a web page the user visits could reach
    `127.0.0.1:8000` through DNS rebinding (`api/main.py:71`).
- **Fix:**
  - For the POC: a shared API token in `.env`, checked by a FastAPI dependency.
  - Let the UI send a reviewer name, and validate it.
  - Add `TrustedHostMiddleware` with `127.0.0.1` and `localhost`.
  - For later: SSO (OIDC) and roles (viewer, reviewer).

### 3.2 A run can be reviewed many times, and double clicks store twice — High
- **Problem:**
  - A completed run accepts unlimited reviews: approve, then reject, then approve
    (`services/rca_service.py:185-193`). There is no unique constraint on `human_reviews`
    (`db/init/02_schema.sql:148-158`).
  - Two clicks on a paused run both resume the graph (`services/rca_service.py:179-183`, `TASK.md:179`).
- **Fix:** decide on one rule: either one review per run, or reviews are an append-only
  history where only the latest counts.
  - For one review per run: add a unique index on `run_id`, and make the status move to
    `reviewed` with a single `UPDATE ... WHERE status IN ('awaiting_review','completed')`.
    Return 409 when 0 rows change.
  - Lock the resume with `SELECT ... FOR UPDATE` on the run row, or with an advisory lock.
- This is a schema change, so it needs approval.

### 3.3 Run flooding, parallel runs, and a deadline that starts in the queue — High
- **Problem:**
  - `POST /analyze` has no rate limit and no per-incident lock, so repeated clicks start
    parallel runs and burn the daily Gemini quota (`api/routes.py:59-63`).
  - The worker pool has 2 threads and an unbounded queue.
  - `deadline_at` is set when the run is *queued*, not when it starts (`services/rca_service.py:81,94`).
    A run that waits in the queue can start already past its deadline, and then silently
    produces a no-LLM report (`orchestration/nodes.py:42-43`).
- **Fix:**
  - Set the deadline when the worker picks the run up.
  - Reject a new run on an incident that already has a `running` run (409), using a partial
    unique index on `(incident_id) WHERE status='running'`.
  - Cap the queue length and return 429 when it is full.

### 3.4 Errors leak internal detail — Medium
- **Problem:** raw exception text, which can include psycopg or SQL messages, is stored as the
  step and run `error` and returned by `GET /runs/{id}` (`orchestration/nodes.py:65`,
  `db/repositories.py:322-336`).
- **Fix:** store a short, fixed message for the user (for example "database error during
  log_analysis"). Log the full exception server-side with `run_id`.

### 3.5 Race on duplicate incident becomes a 500 — Medium
- **Problem:** `create_incident` checks for a duplicate and then inserts (`services/rca_service.py:59-66`).
  Two requests at once both pass the check, and the second `IntegrityError` has no handler.
- **Fix:** catch `psycopg.errors.UniqueViolation` and raise `Conflict` (409).

### 3.6 Smaller API items — Low
- The body-size check reads a chunked body fully into memory before comparing it
  (`api/main.py:83-86`). Read it in pieces and stop at 64 KB.
- `/incidents` has no paging (`api/routes.py:47`), and `get_run` returns the full JSON output
  of every step.
- `/health` checks only the app pool. Add the agent_ro pool, the checkpointer and the worker
  queue depth.
- A missing `PSEUDONYM_SECRET` fails only when an incident is posted (`services/rca_service.py:58`).
  Check it, and its minimum length, at startup.
- `review` runs `graph.invoke` inside the HTTP request (`services/rca_service.py:182`), with no timeout.

---

## 4. Privacy and prompt-injection safety

### 4.1 Masking misses common secrets and PII — High
- **What `privacy/masking.py` masks today:** JWTs, Bearer tokens, `AIza`/`sk-` keys, emails,
  Luhn-checked cards, +91 phone numbers, full-form IPv6, private IPv4, and public IPv4 that
  follows a word like `ip` or `from`.
- **What it misses:**
  - AWS `AKIA…` keys, GitHub `ghp_…` tokens, Slack `xox…` tokens, and `sk-proj-…` keys (line
    34 does not allow the hyphen)
  - `password=`, `secret=` and `token=` pairs, Basic auth headers, PEM private keys, and
    `user:pass@` inside URLs
  - compressed IPv6 like `2001:db8::1` (line 46), and public IPv4 with no key word before it
    (line 61)
  - non-Indian phone numbers, MAC addresses, and names
  - 13- or 19-digit cards written without separators (line 81)
  - an email right after an evidence prefix: `log:customer.one@example.com` stays unmasked, because the
    protected span `[\w#.-]+` swallows `customer.one` (lines 20, 133)
- **Placeholders are only 6 hex characters (24 bits)** (line 90). With a few thousand distinct
  values in a window, two users or IPs can share a placeholder, and the analysis then merges them.
- **Fix:**
  - Add the patterns above, each with a unit test in `tests/unit/test_masking.py`.
  - Make the protected evidence-ref pattern stricter (`log:\d+`, `kb:[A-Z]+-\d+#c\d+`,
    `chg:CHG-\d+`).
  - Widen placeholders to 8–10 hex characters. This changes the stored data and needs a
    re-seed, so it needs approval.
  - Longer term, consider Presidio (it is already listed as LATER in `docs/REVIEW.md`).

### 4.2 Review comments are stored unmasked — Medium
- **Problem:** `services/rca_service.py:191` and `orchestration/nodes.py:265` store the comments as
  typed, which breaks RULES 9. This is already open in `TASK.md:181`.
- **Fix:** run `mask_text` on the comments before `insert_review`, in both paths.

### 4.3 Prompt-injection filter is a short regex list — Medium
- **Problem:** `security/guards.py:11-21` has 9 English patterns, checked one line at a time.
  It is easy to get around:
  - split the phrase across two lines
  - use look-alike Unicode or zero-width characters
  - use another language or base64
  - use phrases it doesn't list, such as "forget the above", "from now on", `user:` or `<|im_start|>`
- **Fix:**
  - Normalise text before checking: NFKC, strip zero-width characters, and join wrapped lines.
  - Add more patterns.
  - Most importantly, keep relying on the structural defences that already exist: tools are
    read-only, the model cannot write SQL, citations must match retrieved IDs, and humans
    review.
  - Add a test file of known bypasses that must stay quarantined.

### 4.4 Audit tables can be edited — Medium
- **Problem:** `rca_app` has `UPDATE` on `human_reviews` and `llm_calls` (`db/init/03_grants.sql`),
  so the review trail and the quota counter can be changed after the fact. Re-seeding also
  wipes `llm_calls`, which resets the local quota count (`TASK.md:182`).
- **Fix:** grant `INSERT, SELECT` only on those tables, and keep the quota count in a table
  the seed job does not truncate. This is a schema/grant change and needs approval.

---

## 5. Database and operations

- **No migrations — Medium.** The schema lives only in `db/init/*.sql`, which runs once on an
  empty volume, so any schema change means wiping all data. Add a small migration step: numbered
  SQL files plus a `schema_version` table, or Alembic. (Adding Alembic is a new dependency.)
- **Pool sizes are fixed at 5/5/4 — Low** (`db/pool.py:29`, `orchestration/graph.py:46`),
  while FastAPI's thread pool is about 40 threads, so under load requests get a 503 after 5 s.
  Move the sizes to `config/rca.env`.
- **`llm_cache` never expires — Low** (`db/init/02_schema.sql:161`). Add `created_at` with a
  TTL cleanup.
- **`rca_eval` has no `statement_timeout` — Low.**
- **Secrets are visible through `docker inspect` — Medium** (`docker-compose.yml:24-27,61-64`).
  The db container keeps every role password after init. Use Docker secrets (files) for the
  shared or production setup.
- **Container hardening — Low:**
  - pin base images by digest
  - add `cap_drop: [ALL]`, `no-new-privileges`, memory limits
  - add a healthcheck on `ui`
- **The seed job uses the Postgres superuser — Medium** (`docker-compose.yml:23,47`). Create a
  separate owner role that is not a superuser.

---

## 6. Testing, CI and project hygiene

- **No CI — High for a team project.** There is no `.github/` folder. Add a GitHub Actions
  workflow with these steps:
  1. `uv sync --locked`
  2. Ruff check and format
  3. `pytest -q`
  4. the Docker integration suite with a seeded small dataset
  5. `pip-audit`, or uv's audit
- **Coverage is not measured.** `pytest-cov` is installed but not used (`pyproject.toml:32,46`).
  Add `--cov=src/rca --cov-report=term-missing` and set a floor.
- **Integration tests skip silently when the DB is down** (`TEST_PLAN.md:50`), and they assume
  the medium seed-42 dataset (`TASK.md:180`). Make CI fail when they are skipped, and let the
  tests seed their own small fixture into a separate schema or database.
- **No UI tests.** Use Streamlit's `AppTest` to cover the main path: pick an incident, analyze,
  see the report, approve.
- **No concurrency tests.** Add pytest cases for two analyses on one incident, a double review,
  and a full queue (§3.2, §3.3).
- **Results are not durable.** `reports/` is git-ignored and re-seeding wipes the runs
  (`TASK.md:177`). Commit the summary `.md` files for the frozen runs, or copy them to `docs/results/`.
- **Docs disagree on small facts:**
  - the test count is 660 in `TEST_PLAN.md:3` and 671 in `docs/PROGRESS.md:18`
  - `TASK.md:3` and `docs/PROGRESS.md:7` say nothing after `9b1abf1` was committed, but `97718da` exists

  Fix both so the manager sees consistent numbers.
- **Dependency floors are loose** (`google-genai>=1.0` is locked at 3.6.1). Raise the floors to
  the major versions actually tested.
- **Ruff fails on `scripts/edge_case_audit.py`** (`TASK.md:71,73`).
- **Test incidents clutter the picker** (`TASK.md:178`). Add a `source` column (seed/custom/test),
  filter by it in the UI, and add a delete endpoint for custom incidents (needs approval).

---

## 7. Observability

- Only the `rca` logger writes JSON (`log_format.py`). Uvicorn access logs are plain text, and
  there is no request ID. Add a middleware that sets `request_id`, and configure uvicorn to use
  the same formatter.
- There is no metrics endpoint. Expose `/metrics` (Prometheus format) with these figures:
  - runs by status
  - LLM calls and tokens
  - fallback rate
  - review rate
  - p95 latency
  - queue depth
- Add a simple dashboard page in the UI showing these, plus approve/correct/reject rates over
  time. That turns human reviews into a feedback signal.

---

## 8. Product improvements (beyond fixing holes)

1. **Use the review feedback.** Corrections (category, origin) are stored but never used. Feed
   approved and corrected runs back as KB entries ("past incidents") so the next similar
   incident retrieves them.
2. **Show *why* it chose the origin**: a small timeline chart of the first failing spans per
   service, from data that correlation already builds (`timeline`).
3. **Real log input:** an upload or connector that maps a JSON/CSV log export into
   `log_events`, with a field-mapping step. This is the first thing a pilot needs.
4. **Metrics as evidence:** many root causes (CPU, memory, disk) show in metrics before logs.
   A read-only metrics tool would raise accuracy on OOM, disk-full and pool-exhaustion cases.
5. **Compare runs:** let the engineer re-run with a wider window and see what changed.

---

## 9. Suggested order of work

| Step | Items | Why first |
|---|---|---|
| 0 | §2.7 expanded search overwritten, §2.8 unsupported claims skip review, §2.10 cap = threshold, §2.11 unknown-service crash | Done 2026-12-01. Confirmed bugs, small fixes, each with a regression test |
| 1 | §4.2 mask comments, §3.5 409 on duplicate, §3.4 hide raw errors, §3.6 secret check at startup | Small, safe, no approval needed |
| 2 | §3.3 deadline at pickup + run lock, §3.2 one review per run | Fix real bugs users can hit (schema change: approval) |
| 3 | §4.1 masking patterns + tests, §4.3 normalise before quarantine | Privacy promises in SECURITY.md |
| 4 | §6 CI + coverage + concurrency tests | Stops regressions from here on |
| 5 | §2.1 independent eval set, §2.2 evidence-based confidence, §2.3 runner-up review trigger | Proves the model's value, which is the headline claim |
| 6 | §2.4/§2.5 open world + no-trace fallback, §3.1 auth, §5 migrations | Needed before any real-log pilot |
| 7 | §7, §8 | Growth after the POC |
