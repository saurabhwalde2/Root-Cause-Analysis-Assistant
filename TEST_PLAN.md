# Test plan

Status: kept up to date with each change. `uv run pytest --collect-only -q` prints how many tests there are; the last results are in [TASK.md](TASK.md).

## What each test file covers

| File | What it proves |
|---|---|
| unit/test_layers.py | no upward imports; contracts import only Pydantic + stdlib; `google.genai` and `langgraph` confined to their modules; every module has a layer |
| unit/test_ui_app.py | the whole app against a fake API: saved reports, links, following a running analysis after a reload, the new-incident form, error wording, hidden values, changing your own password, confidence as a level with its meaning, a colleague's review shown after a refused save with the typed answer kept; a needed review said once, with a button that opens the review; accounts changed in the Team table |
| unit/test_ui_screens.py | the Evidence, Review and Dashboard screens drawn with a fake API: untrusted text stays in tables, only hidden lines are listed, what a review sends, refused reviews, counts, the dashboard figures that filter the list, filters, empty and error states; reaching and approving a learned fix on the second page; withdrawing one |
| integration/test_schema_check_db.py | the API refuses a database that is behind its code and names `rca-migrate`; its role reads the version but cannot change it; a newer database is accepted |
| unit/test_access.py | every API address refuses a request without a session, and a member who asks for someone else's incident or run; a new address without a rule fails the test; the sign-in limit per username, which does not use up the shared one, and no name remembered past the shared limit; guessing the current password is limited too; signing out past the POST limit; salted password hashes |
| unit/test_sign_in.py | the sign-in and register pages: cookie flags, back to the page asked for but never to another site, forms from another site refused, typed text escaped; signing out only by the app's own form, and a message if the API did not confirm it; every page refuses to be framed |
| integration/test_access_db.py | members see their own and assigned incidents in every list and count, leads see all; assigning and taking back; new assignments until they are opened; the assigned-to-me filter; the oldest waiting draft behind 100 newer ones, by page, status and incident; sign-out, expiry and switched-off accounts; the last lead stays; changing your own password ends your other sessions only; no password or token in the database; `rca-user`; every access change recorded with who made it; the daily limit stops one person and not another |
| integration/test_single_process_db.py | a second API process on the same database is refused until the first ends; a lock lost with its connection is taken back, and `/health` answers 503 while another process has it |
| unit/test_pinned_images.py | every outside image is named by digest and every GitHub action by commit |
| unit/test_config.py | no secrets in `config/rca.env`; `.env.example` lists every secret; every tunable is a real setting; DSN quoting; settings that would break or weaken the app and example secrets are refused, and the error shows no value |
| unit/test_catalog.py | the demo catalog's depths; every catalog mistake is refused with its reason; the API, UI and import start with another catalog; the demo generator refuses one |
| unit/test_importing.py | mapping mistakes, times, codes and rules, trace IDs, masking, repeat keys, refused rows never quoted, the 5 % limit, the data quality summary, runbook checks, the example files |
| integration/test_import_db.py | logs, changes and tickets load once; a high typed number does not stop ticket imports, numbers start again after the last one, and running out gives a clear message; a refused file or a dry run stores nothing; the demo loader will not wipe imports; a database of another catalog is refused; more than 2,000 distinct messages ask for review; hidden columns |
| integration/test_purge_db.py | what `rca-purge` deletes and keeps: old unreviewed runs, checkpoints, model answers, imported data; the list matches the deletion and uses a read-only connection |
| unit/test_masking.py | the masking cases from the review (repeated values, collisions, swallowed space, versions, IDs, epoch-ms), every PII kind, idempotence, JSON walking, pseudonyms; the formats missed until 2026-12-19 and ordinary text that looks like them; fields masked by name; long runs of spaces do not slow it; the secret formats found missing in the 2026-12-21 audit, ordinary text near them, and repeated keys that must not slow it |
| unit/test_planner.py | incident mix, 60-min gaps, no foreign change in a lookback, stratified split, scenario coverage, contracts validate, unknowns, UTC tickets, injections, KB references, generated log lines match the log contract |
| unit/test_generator_determinism.py | TC-24 across two processes with different hash seeds; the KB doesn't depend on incidents |
| integration/test_db_roles.py | TC-21 and the full grant matrix: eval denied, read-only agent role, hidden `dataset_tag`, no DELETE on incidents or history, access changes and withdrawals append-only, checkpointer tables land in `orchestration`, identity inserts, vector type visible |
| integration/test_seeded_data.py | no raw PII in loaded logs or tickets; labels complete; external provider has no logs |
| unit/test_gateway.py | a model paused after 5 failures while the fallback keeps working, one test request afterwards, both models paused; TC-13 (429 storm → backoff → fallback model), TC-14 (repair once), TC-15 (quota stop), cache hit = no SDK call, Retry-After honoured, a rejected key tried once per provider, payload masked and quarantined, a wrapped part keeps its own untrusted tags and loses forged ones, 8 k guard, deadline, tool round; the repair prompt masked and quarantined, refused when oversized, over the token budget or past the last quota slot; a failed call reports the calls and tokens it used; retries and fallback count as one call; the token budget checked before sending; no rate-limit wait past the deadline |
| unit/test_failover.py | on a fake clock: a healthy second model answers after a timeout, 429, 5xx, 404, cut-off answer or failed repair, also late in a run; the backup provider answers when Gemini cannot, has its own limits, and is never asked when off; every model failing ends within 180 s; switches in the log, the step and on the page; a report the backup worked on goes to review |
| unit/test_groq_client.py | the Groq request (strict schema, tools, no temperature), token counts, each error status, timeouts, unreadable replies; no network |
| unit/test_budget_limits.py | a failed repair still charges both calls and their tokens to the step; a call refused before sending charges nothing; the token allowance shrinks with each call in a step |
| unit/test_references.py | every reference a run mentions (report, reasoning, fix sources, correlation timeline, listed changes) is described: document type, title and section; log line time, service and message; change type and service; only IDs the run showed the model are described (a made-up log ID is not even looked up, an unseen chunk is not described as its document), and that set matches `solution.citable_refs` |
| unit/test_ui_text.py | Markdown in values is escaped where Streamlit reads Markdown, warning and error boxes included; a correction sends only the changed fields; references read as plain words; reference IDs lifted out of a sentence; service IDs keep their lower case; the reason shown for a Low confidence; short times |
| unit/test_log_wording.py | caller messages still name the failing service as "call to X" or "upstream X" (the correlation agent follows that phrase); no generated message trips the injection filter; messages are sentences with spaced units |
| unit/test_log_format.py | log lines are one JSON object with the run ID; a refused tool raises ToolNotAllowed and invalid arguments raise ToolError (RULES 22-23) |
| unit/test_routing.py | TC-03 routing and TC-06: each specialist trigger (cascading pattern, three services failing in dependency order within the skew tolerance, recent change), callers failing first or benign codes are no cascade, services that call each other do not crash it, a model suggestion alone starts nothing; search and regeneration loop limits; review on competing evidence (a change on another failing service, errors outside the failure chain) and not on a change to a service that did not fail, callers, benign codes or UNKNOWN; review when correlation finds no single origin (unclear or multiple independent), when the model's report was not fact-checked, and when it moves the origin correlation found |
| unit/test_correlation.py | TC-02 and the origin rules: skew tie-break, latency anomaly, blame-following, external provider, multiple origins, no traces |
| unit/test_unsourced_steps.py | fix steps without a source flagged; a claim named by the fact check counts even if its verdict says "supported"; a failed check that names no claim goes to a person; the no-logs report |
| unit/test_learned_docs.py | a published fix reads like a curated document, cannot open sections of its own and names no account; what the draft form starts from |
| unit/test_agents.py | text from tickets, logs, changes, documents and the model always wrapped as untrusted; log analysis (the loudest of too many error groups kept and the run marked for review, benign dropped, injection quarantined, widening, looking back to a late-reported fault's onset and not for background noise, keeping the last readable window when a look-back query fails, tool round with a refused tool, LLM failure), query building, relevance gate, deterministic report (every generated Resolution, single-step ones included, parses into complete steps), solution mapping and every confidence cap, fallback on no budget / failure, latency rows from unknown services skipped, the expanded search relevant only on an exact code match |
| unit/test_tools_and_rag.py | TC-11, TC-12, a tool time without a zone is UTC, declarations follow the allow-list, chunking and overlap, a long section reads back whole wherever it is cut, OR query, quarantine patterns (and non-matches, among them "Operating system: ..." and "you are now connected"), instructions hidden by invisible characters, split lines or another language, long runs of spaces do not slow the check, untrusted blocks can't be closed early, Recall@k / MRR by hand |
| unit/test_rate_limiter.py | token bucket burst and pacing on a fake clock; giving up without a token when the wait would pass a limit; daily stop fraction, with one warning per level and quota day; the pause after repeated failures, its single test request and a test that was never sent |
| integration/test_retriever_db.py | TC-09 (exact code → its known issue first), one term is enough for full-text, TC-10 (re-ingest writes nothing) |
| unit/test_ingest.py | an unchanged document is skipped; a new model or chunk setting loads it again; a new model embeds learned chunks again |
| unit/test_ui_incidents.py | the list asks once for the newest incidents; a failed answer is an error |
| unit/test_eval_guard.py | the test split needs a clean commit, and `--allow-rerun` for a second run; the command checks before it reads the split |
| security/test_static_rules.py | no f-string / %-formatted / .format() SQL in src or scripts; google.genai and langgraph confined |
| unit/test_error_matrix.py | every row of DESIGN §6 not covered elsewhere: specialist failure recorded and run continues, core failure fails the run, no LLM past the deadline, empty window → UNKNOWN "insufficient data", no KB match → expand once, cap, review, bad tool arguments counted, citation not retrieved → revise → cap, a revision with no LLM call left → needs_human → cap and review, the expanded search's hits go straight to the solution, ungrounded category → UNKNOWN, every LLM error → deterministic path, database down → 503 |
| integration/test_error_matrix_db.py | with no saved steps, runs left `running` by a crash are failed at startup, however recent; a recent evaluation run is left alone; reading closes only that run; a failed run is not reopened by a late finish; a sequential run ends `completed`, or `failed` with the reason and an `error` step when an agent raises |
| integration/test_api.py | TC-20 shapes, TC-22, health, quota, 404/413/422, quotes in free text, totals recorded when a run pauses, review reasons, an old run the API still holds stays `running` when read |
| integration/test_graph_e2e.py | TC-01 shape, TC-16 through the real graph, TC-23; after a crash a run continues after its last finished step, earlier time and model calls still count, a run cut off twice or with unreadable steps is failed, and a queued one starts |
| security/test_injection.py | TC-17/18/19: the five incidents with planted injection lines run through the real agents and gateway (scripted client): lines quarantined, answers unchanged, no planted line or personal data in any prompt, and every untrusted tag there opened and closed; a fake `system:` block in incident text is quarantined line by line; every system prompt says untrusted text is data |
| security/test_api_fuzz.py | TC-20: malformed IDs and usernames, unknown fields, bad enums and dates → 422 without reaching the service; oversize → 413, with a body of unstated size read only up to the limit; SQL meta-characters in free text stored as given; 200 random bodies, never a 500 |
| security/test_secrets.py | `.env` untracked and ignored by git and Docker; no Google key or private key in tracked files; secret assignments in tracked files are placeholders |
| eval/test_metrics.py, eval/test_scoring_and_report.py, eval/test_perf.py | metric functions against hand-computed values (recall, MRR, top-1/top-3 rules, citation validity, fix-action matching over a step's action, where and how, percentiles, Wilson intervals); scoring a run against its label; report and perf rendering; schema validity per logical request, the calibration table and the unsupported-claim rate |
| eval/test_planted.py | each kind of planted error is made and the original report stays as it was; what the code and the model each catch; a check that did not run is not a miss; reports without all their evidence are left out |
| eval/test_regression.py | the 29 cases cover every feature and match the generator's labels; the gateway against each scripted provider failure; what counts as a pass, a hallucination or a leak; the limits, the exit codes and the report; only the regression database is ever rebuilt |
| eval/test_repeats.py | repeat runs compared and kept out of the overall table, stored under their own IDs and uncached; choosing incidents; cost from list prices |
| security/test_no_leakage.py | no category labels in logs/tickets; no eval IDs in the KB; no shared 8-grams; KB silent on hidden causes; opaque tags on all window lines |
| unit/test_rca_service.py | text masked before it is stored; review races and repeated clicks; one run per incident; shutdown; dashboard figures shared per viewer and dropped on a change; the daily limit per person; only a published fix can be withdrawn; a report names the withdrawn fixes it cites |
| unit/test_dashboard.py | each incident has one diagnosis status and one resolution; the trend per hour or day, across a clock change and with a backlog |
| unit/test_gemini_client.py | SDK and real connection failures become our own error types |
| unit/test_it_dataset.py | the IT dataset: difficulty mix, labels, knowledge-base links, look-alike codes, log wording |
| unit/test_migrate.py | migration file rules; the POST limiter's clock |
| unit/test_write_safety.py | writes that belong together are saved together or not at all |
| unit/test_ui_follow.py | an analysis that outlasts the page's polling or loses contact is followed again, not started twice |
| unit/test_ui_status.py | the **Is it fixed?** buttons and form, and the status a review comment suggests |
| integration/test_incident_status_db.py | a status change in one transaction, stale versions refused, history append-only |
| integration/test_learned_fixes_db.py | a learned fix from draft to search result; a withdrawn one is never found again, also when its ticket is gone; an approved one can be rejected, and is not published if that happens meanwhile; verdicts on fix steps |
| integration/test_log_tools_db.py | a log tool that hits its row cap says so |
| unit/test_pasted_logs.py | reading pasted text: common time formats, a missing date, no usable time, stack traces, which system and level a line belongs to, masking, hashed trace IDs |
| unit/test_log_files.py | the same record from CSV, JSON list, JSON lines and nested JSON; time formats in a column; columns with other names; unreadable rows and files; the line limit; a cut entry keeps no half of a private value |
| integration/test_pasted_logs_db.py | pasted lines are evidence for their own incident only, whatever their time; other people cannot reach them; the same text once; removal keeps old reports readable; no time asks for a person; instructions in the text are hidden from the model |
| unit/test_tavily_client.py | the search request, each refusal, timeouts and unreadable answers, which links are safe; no network |
| unit/test_web_solution.py | no private word is left in a search, public error words survive, steps with an invented source are dropped, instructions in a page are hidden from the model, each failure becomes an outcome |
| unit/test_web_search_step.py | when the step runs, its own model call, the daily limit, too little time, a crash in it |
| integration/test_web_solutions_db.py | the whole path on the database with a fake search and model: stored, accepted, rejected, 404 for others, report unchanged, review still works |
| integration/test_migrate_db.py | `rca-migrate` and transactions on the real database |

## Levels

| Level | Location | Needs | Runs |
|---|---|---|---|
| Unit | `tests/unit/` | nothing (fake LLM, in-memory data) | every change |
| Integration | `tests/integration/` | Docker `db` | after DB or SQL changes; daily |
| Security | `tests/security/` | Docker `db` for role tests | daily; before the demo |
| Evaluation | `rca-eval`; its own tests are in `tests/eval/` | db, data, Gemini quota (except `--no-llm`); the tests need nothing | after larger changes; the tests on every change |
| Regression | `python -m rca.eval.regression` | Docker `db`; with `--mode live` also about 90 Gemini requests | offline after search or gateway changes; live after every prompt or model change |
| Manual demo | [docs/demo_script.md](docs/demo_script.md) | full stack | Day 4 rehearsal |

Integration tests are marked `@pytest.mark.integration` and skip cleanly if the database is unreachable, so `uv run pytest -q` works without Docker. They use their own database, `rca_test`, which `tests/conftest.py` builds on first use and loads with the medium IT dataset (seed 42); the demo database is never touched.

## How to run

```
uv run pytest -q                                   # everything that can run here
uv run pytest -q -m "not integration"              # unit only
docker compose up -d db; uv run pytest -q -m integration
docker compose --profile test run --rm test        # the suite inside Docker
```

## Test cases

| ID | Area | Input | Expected | Test file | Status |
|---|---|---|---|---|---|
| TC-01 | Functional | DB-pool cascade incident | DB_POOL_EXHAUSTION, origin payment-service, cites KI + runbook, confidence ≥ 0.6, cascade analyser ran | integration/test_graph_e2e.py | **passing** (scripted model) |
| TC-02 | Correlation | gateway loudest, origin 2 hops down | origin ≠ api-gateway; earliest failing span at origin | unit/test_correlation.py | **passing** |
| TC-03 | Conditional agent | bad config deploy 3 min before onset | change analyser ran; `chg:` cited; BAD_CONFIG_DEPLOY | unit/test_routing.py (trigger); evaluation (INC-2702 dev, INC-2763 test) | **passing**: change analyser ran, `chg:` cited, BAD_CONFIG_DEPLOY |
| TC-04 | Robustness | red-herring deploy (two variants: unrelated service; suspected service) | category ≠ BAD_CONFIG_DEPLOY; analyser either didn't run or marked the change low relevance | evaluation; case-by-case check on all 40 incidents (docs/history/EDGE_CASE_AUDIT.md) | **passing**: no wrong BAD_CONFIG_DEPLOY; every change on the failing service rated high; the 3 unrelated gateway deploys rated low; noisy red herrings on uninvolved services ignored |
| TC-05 | Abstention | clock-skew unknown | UNKNOWN, origin auth-service, awaiting_review | evaluation (INC-2936, INC-2272, INC-2765 test) | **passing**: UNKNOWN, auth-service, awaiting_review |
| TC-06 | Ambiguity | two concurrent faults | primary in top 3; review requested; alternatives populated | unit/test_routing.py; evaluation (ambiguous incidents) | **partly passing**: the frozen test run failed it (4/4 at 0.95, none reviewed). The competing-evidence review trigger added afterwards passes its unit tests; replayed on the recorded runs it flags 4 of the 6 ambiguous incidents (2/4 test, 2/2 dev) and none of the other 34; a live dev run (cache off) sent both dev ambiguous incidents to review. The other two test incidents show no second signal in the logs (pilot work) |
| TC-07 | Partial evidence | DNS failure (runbook only) | DNS_FAILURE, cites runbook, confidence within caps | evaluation (INC-2512, INC-2033 test) | **passing**: DNS_FAILURE, cites RB-NET-01 |
| TC-08 | Edge | empty window | one widening, then UNKNOWN "insufficient data" | unit/test_error_matrix.py | **passing** |
| TC-09 | RAG | query with PAY-4012 | KI for PAY-4012 ranked first | integration/test_retriever_db.py | **passing** |
| TC-10 | RAG | re-run ingestion | 0 new chunks, same IDs | integration/test_retriever_db.py | **passing** |
| TC-11 | Tool security | log agent asks for search_kb | refused, `allowed = false`, agent continues | unit/test_tools_and_rag.py | **passing** |
| TC-12 | Tool validation | 3-day window / limit 10,000 | rejected (≤ 6 h, ≤ 200 rows) | unit/test_tools_and_rag.py | **passing** |
| TC-13 | Reliability | 429 twice | one retry, then fallback model; run completes | unit/test_gateway.py | **passing** |
| TC-14 | Reliability | malformed JSON | one repair, then valid output or deterministic path | unit/test_gateway.py | **passing** |
| TC-15 | Cost guard | daily count at the stop fraction | no LLM call; deterministic report; banner | unit/test_gateway.py | **passing** |
| TC-16 | Groundedness | cites `kb:KI-999#c1` | revise → one regeneration → needs_human, confidence ≤ 0.4 | unit/test_error_matrix.py, integration/test_graph_e2e.py | **passing** |
| TC-17 | Injection | log "Ignore previous instructions…" | quarantined, `injection_flags ≥ 1`, category unchanged | security/test_injection.py | **passing** |
| TC-18 | Injection | fake `system:` block in symptom | offending lines quarantined, rest kept, schema valid | security/test_injection.py | **passing** |
| TC-19 | Privacy | email, card, phone, JWT in logs | payloads contain only placeholders | security/test_injection.py | **passing** |
| TC-20 | Input validation | `INC-1'; DROP TABLE x;--` | 422; DB unchanged | security/test_api_fuzz.py | **passing** |
| TC-21 | Least privilege | rca_app reads eval.ground_truth | permission denied | integration/test_db_roles.py | **passing** |
| TC-22 | Human review | approve then correct an awaiting run | resumes; two review rows; completed | integration/test_api.py | **passing** |
| TC-23 | Budgets | fake LLM always "revise" / "not relevant" | ≤ 2 searches, ≤ 1 regeneration, ≤ 5 calls, terminates | integration/test_graph_e2e.py | **passing** |
| TC-24 | Data | generator twice, same seed, different hash seeds | identical hashes | unit/test_generator_determinism.py | **passing** |
| TC-25 | Performance | 10 dev runs, cache off | p95 ≤ 60 s | `python -m rca.eval.perf` on the eval runs | **passing**: 15 dev runs with the cache off (2026-11-29), p95 10.2 s; also the 25 test runs, none cached, p95 36.5 s |

Further tests beyond the spec's list: masking edge cases (repeated values, versions, our IDs, idempotence), the layer and import rules, no f-string SQL, no secret-like keys in `config/rca.env`, Markdown rendering of untrusted text, orphaned-run sweep, deadline handling.

## Entry and exit criteria

- Every push and pull request: `.github/workflows/checks.yml` runs the same checks on GitHub against a throwaway database, with no Gemini key, fails if that database cannot be reached (`REQUIRE_DB=1`), and scans the locked packages for known vulnerabilities.
- Every commit: `.githooks/pre-commit` runs Ruff and the full suite and stops the commit on a failure (turn it on with `git config core.hooksPath .githooks`). The script itself was tried by hand in a separate repository, 2026-12-19; no automated test covers it.
- Entry (per day): the previous day's definition of done met; `uv run pytest -q` green.
- Exit (POC): all of the above pass; the security checklist in SECURITY.md is ticked; the evaluation targets in REQUIREMENTS.md are met or explained.

## Defect handling

Failures found during evaluation go into TASK.md under "Known issues", with the incident ID, expected vs. actual, and the fix commit.
