"""Database access for the application role (rca_app): runs, steps, tool and LLM calls, cache.

All SQL is fixed and parameterised. Each method borrows an autocommit connection from the
`connect` factory (a pool), so a failing run never leaves a half-written transaction behind.
Reads return plain dicts keyed by column name (or by the column's SQL alias).
"""

import dataclasses
import json
import uuid
from collections.abc import Callable
from contextlib import AbstractContextManager
from dataclasses import dataclass
from typing import Any

import psycopg
from psycopg.rows import dict_row
from psycopg.types.json import Jsonb

Connect = Callable[[], AbstractContextManager[psycopg.Connection]]


@dataclass
class LLMCallRecord:
    """One row of app.llm_calls: a request to the model, or a cache hit."""

    task: str
    model: str
    run_id: str | None = None
    agent_name: str | None = None
    attempt: int = 1
    cached: bool = False
    valid_first_try: bool | None = None
    repaired: bool = False
    tokens_in: int = 0
    tokens_out: int = 0
    tokens_thinking: int = 0
    latency_ms: int | None = None
    wait_ms: int = 0
    error: str | None = None


class Repository:
    """Reads and writes of the rca_app role: runs, steps, calls, cache, reviews."""

    def __init__(self, connect: Connect) -> None:
        """Keep the connection factory (a pool's `connection`)."""
        self._connect = connect

    def _exec(self, sql: str, params: Any = None) -> list[tuple]:
        """Run one statement; return its rows as tuples (empty for statements without rows)."""
        with self._connect() as conn:
            cursor = conn.execute(sql, params)
            return cursor.fetchall() if cursor.description else []

    def _dicts(self, sql: str, params: Any = None) -> list[dict[str, Any]]:
        """Run one query; return its rows as dicts keyed by column name."""
        with self._connect() as conn, conn.cursor(row_factory=dict_row) as cursor:
            return cursor.execute(sql, params).fetchall()

    def ping(self) -> None:
        """Round-trip to the database; raises psycopg.Error or PoolTimeout if it is down."""
        self._exec("SELECT 1")

    # ------------------------------------------------------------------ runs and steps
    def start_run(self, incident_id: str, run_mode: str = "demo", model: str | None = None) -> str:
        """Insert a run in status `running` and return its new ID."""
        run_id = str(uuid.uuid4())
        self._exec(
            "INSERT INTO app.analysis_runs (run_id, incident_id, run_mode, status, model_name) "
            "VALUES (%s, %s, %s, 'running', %s)",
            (run_id, incident_id, run_mode, model),
        )
        return run_id

    def start_step(self, run_id: str, agent_name: str, reason: str | None = None) -> int:
        """Insert an agent step and return its ID."""
        return self._exec(
            "INSERT INTO app.agent_steps (run_id, agent_name, status, reason) "
            "VALUES (%s, %s, 'ok', %s) RETURNING step_id",
            (run_id, agent_name, reason),
        )[0][0]

    def finish_step(
        self,
        step_id: int,
        status: str,
        output: dict | None,
        llm_calls: int,
        tokens_in: int,
        tokens_out: int,
        duration_ms: int,
        error: str | None = None,
    ) -> None:
        """Record a step's outcome, output and usage."""
        self._exec(
            "UPDATE app.agent_steps SET status = %s, output = %s, llm_calls = %s, tokens_in = %s, "
            "tokens_out = %s, duration_ms = %s, error = %s WHERE step_id = %s",
            (
                status,
                Jsonb(output) if output is not None else None,
                llm_calls,
                tokens_in,
                tokens_out,
                duration_ms,
                error,
                step_id,
            ),
        )

    # ------------------------------------------------------------------ calls
    def record_tool_call(
        self,
        step_id: int | None,
        tool_name: str,
        args: dict,
        rows: int | None,
        allowed: bool,
        duration_ms: int,
        error: str | None,
    ) -> None:
        """Record one tool call; skipped for calls outside a step."""
        if step_id is None:
            return
        json_args = json.loads(json.dumps(args, default=str))  # datetimes become strings
        self._exec(
            "INSERT INTO app.tool_calls (step_id, tool_name, args, rows_returned, allowed, "
            "duration_ms, error) VALUES (%s, %s, %s, %s, %s, %s, %s)",
            (step_id, tool_name, Jsonb(json_args), rows, allowed, duration_ms, error),
        )

    def record_llm_call(self, record: LLMCallRecord) -> None:
        """Record one model request or cache hit."""
        self._exec(
            "INSERT INTO app.llm_calls (run_id, agent_name, task, model, attempt, cached, "
            "valid_first_try, repaired, tokens_in, tokens_out, tokens_thinking, latency_ms, "
            "wait_ms, error) VALUES (%(run_id)s, %(agent_name)s, %(task)s, %(model)s, "
            "%(attempt)s, %(cached)s, %(valid_first_try)s, %(repaired)s, %(tokens_in)s, "
            "%(tokens_out)s, %(tokens_thinking)s, %(latency_ms)s, %(wait_ms)s, %(error)s)",
            dataclasses.asdict(record),
        )

    def requests_today(self, model: str) -> int:
        """Requests sent to `model` on the current quota day (America/Los_Angeles)."""
        return self._exec(
            "SELECT count(*) FROM app.llm_calls WHERE NOT cached AND model = %s "
            "AND usage_date_pt = (now() AT TIME ZONE 'America/Los_Angeles')::date",
            (model,),
        )[0][0]

    # ------------------------------------------------------------------ response cache
    def cache_get(self, key: str) -> dict | None:
        """A cached response for `key`, counting the hit; None on a miss."""
        rows = self._exec(
            "UPDATE app.llm_cache SET hits = hits + 1 WHERE cache_key = %s RETURNING response",
            (key,),
        )
        return rows[0][0] if rows else None

    def cache_put(
        self, key: str, model: str, response: dict, tokens_in: int, tokens_out: int
    ) -> None:
        """Store a response under `key`; the first answer stored wins."""
        self._exec(
            "INSERT INTO app.llm_cache (cache_key, model, response, tokens_in, tokens_out) "
            "VALUES (%s, %s, %s, %s, %s) ON CONFLICT (cache_key) DO NOTHING",
            (key, model, Jsonb(response), tokens_in, tokens_out),
        )

    # ------------------------------------------------------------------ run lifecycle
    def finish_run(
        self,
        run_id: str,
        status: str,
        fallback_model: str,
        deterministic: bool,
        error: str | None = None,
    ) -> None:
        """Close a run, or pause it for review: status, latency and totals.

        A run already `failed` stays failed: a run closed as an orphan cannot be reopened by a
        process that turns out to have been alive. Calls are the steps' logical calls, counted
        the way the run budget counts them: a call that failed after reaching the model counts,
        retries and the fallback model do not count again. Tokens and rate-limit wait come from
        the recorded requests. Latency is set the first time only, so a reviewed run reports how
        long the analysis took, not how long the reviewer took to answer.
        """
        self._exec(
            """
            UPDATE app.analysis_runs r SET
              status = %(status)s, error = COALESCE(%(error)s, r.error),
              finished_at = now(),
              latency_ms = COALESCE(
                r.latency_ms, (extract(epoch FROM now() - r.started_at) * 1000)::int
              ),
              used_fallback = totals.used_fallback, deterministic = %(deterministic)s,
              llm_calls = (SELECT COALESCE(sum(s.llm_calls), 0) FROM app.agent_steps s
                           WHERE s.run_id = r.run_id),
              tokens_in = totals.tokens_in,
              tokens_out = totals.tokens_out, tokens_thinking = totals.tokens_thinking,
              rate_limit_wait_ms = totals.wait_ms
            FROM (SELECT COALESCE(sum(tokens_in), 0) AS tokens_in,
                         COALESCE(sum(tokens_out), 0) AS tokens_out,
                         COALESCE(sum(tokens_thinking), 0) AS tokens_thinking,
                         COALESCE(sum(wait_ms), 0) AS wait_ms,
                         COALESCE(bool_or(model = %(fallback_model)s AND error IS NULL
                                          AND NOT cached), false) AS used_fallback
                  FROM app.llm_calls WHERE run_id = %(run_id)s) totals
            WHERE r.run_id = %(run_id)s AND r.status <> 'failed'
            """,
            {
                "status": status,
                "error": error,
                "fallback_model": fallback_model,
                "deterministic": deterministic,
                "run_id": run_id,
            },
        )

    def save_report(self, run_id: str, report: dict, needs_review: bool) -> None:
        """Insert or replace a run's report."""
        solution = {
            "fix": report.get("recommended_fix", []),
            "verification": report.get("verification_steps", []),
        }
        self._exec(
            "INSERT INTO app.rca_reports (run_id, root_cause_category, origin_service, summary, "
            "confidence, evidence, solution, needs_review, report) "
            "VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s) "
            "ON CONFLICT (run_id) DO UPDATE SET "
            "root_cause_category = EXCLUDED.root_cause_category, "
            "origin_service = EXCLUDED.origin_service, summary = EXCLUDED.summary, "
            "confidence = EXCLUDED.confidence, evidence = EXCLUDED.evidence, "
            "solution = EXCLUDED.solution, needs_review = EXCLUDED.needs_review, "
            "report = EXCLUDED.report",
            (
                run_id,
                report["root_cause_category"],
                report.get("origin_service"),
                report["summary"],
                report["confidence"],
                Jsonb(report.get("evidence_refs", [])),
                Jsonb(solution),
                needs_review,
                Jsonb(report),
            ),
        )

    def insert_review(
        self,
        run_id: str,
        decision: str,
        category: str | None,
        origin: str | None,
        comments: str | None,
        reviewer: str,
    ) -> None:
        """Record a human review of a run."""
        self._exec(
            "INSERT INTO app.human_reviews (run_id, decision, corrected_category, "
            "corrected_origin, comments, reviewer) VALUES (%s, %s, %s, %s, %s, %s)",
            (run_id, decision, category, origin, comments, reviewer),
        )

    def sweep_orphans(self, older_than_s: int) -> int:
        """Fail runs left 'running' by a previous process (e.g. the API restarted mid-run)."""
        rows = self._exec(
            "UPDATE app.analysis_runs SET status = 'failed', finished_at = now(), "
            "error = 'interrupted by restart' WHERE status = 'running' "
            "AND started_at < now() - make_interval(secs => %s) RETURNING run_id",
            (older_than_s,),
        )
        return len(rows)

    def fail_orphan(self, run_id: str, older_than_s: int) -> bool:
        """Fail one run if it is still 'running' after `older_than_s`; True if it was."""
        rows = self._exec(
            "UPDATE app.analysis_runs SET status = 'failed', finished_at = now(), "
            "error = 'interrupted by restart' WHERE run_id = %s AND status = 'running' "
            "AND started_at < now() - make_interval(secs => %s) RETURNING run_id",
            (run_id, older_than_s),
        )
        return bool(rows)

    # ------------------------------------------------------------------ reads for the API
    def list_incidents(self) -> list[dict]:
        """Every incident, oldest first."""
        return self._dicts(
            "SELECT incident_id, title, severity, reported_at, affected_services "
            "FROM app.incidents ORDER BY reported_at"
        )

    def get_incident(self, incident_id: str) -> dict | None:
        """One incident row, or None."""
        rows = self._dicts(
            "SELECT incident_id, title, symptom, severity, reported_at, affected_services "
            "FROM app.incidents WHERE incident_id = %s",
            (incident_id,),
        )
        return rows[0] if rows else None

    def create_incident(self, incident: dict) -> None:
        """Insert a (masked) incident."""
        self._exec(
            "INSERT INTO app.incidents (incident_id, title, reported_at, severity, symptom, "
            "affected_services) VALUES (%(incident_id)s, %(title)s, %(reported_at)s, "
            "%(severity)s, %(symptom)s, %(affected_services)s)",
            incident,
        )

    def set_window(self, incident_id: str, start: Any, end: Any) -> None:
        """Record the analysis window intake chose for an incident."""
        self._exec(
            "UPDATE app.incidents SET window_start = %s, window_end = %s WHERE incident_id = %s",
            (start, end, incident_id),
        )

    def get_run(self, run_id: str) -> dict | None:
        """A run with its steps, report and reviews: everything the UI shows for one analysis."""
        runs = self._dicts(
            "SELECT r.run_id::text AS run_id, incident_id, run_mode, status, model_name, "
            "started_at, finished_at, llm_calls, tokens_in, tokens_out, tokens_thinking, "
            "rate_limit_wait_ms, latency_ms, used_fallback, deterministic, error, "
            "(SELECT count(*) FROM app.llm_calls c WHERE c.run_id = r.run_id AND c.cached) "
            "AS cache_hits FROM app.analysis_runs r WHERE r.run_id = %s",
            (run_id,),
        )
        if not runs:
            return None
        run = runs[0]
        run["steps"] = self._dicts(
            "SELECT s.agent_name AS agent, s.status, s.reason, s.llm_calls, s.tokens_in, "
            "s.tokens_out, s.duration_ms, s.error, count(t.call_id) AS tool_calls, "
            "count(t.call_id) FILTER (WHERE NOT t.allowed) AS refused_tools, s.output "
            "FROM app.agent_steps s LEFT JOIN app.tool_calls t USING (step_id) "
            "WHERE s.run_id = %s GROUP BY s.step_id ORDER BY s.step_id",
            (run_id,),
        )
        reports = self._dicts(
            "SELECT report, needs_review FROM app.rca_reports WHERE run_id = %s", (run_id,)
        )
        run["report"] = reports[0]["report"] if reports else None
        run["needs_review"] = reports[0]["needs_review"] if reports else None
        run["reviews"] = self._dicts(
            "SELECT decision, corrected_category, corrected_origin, comments, reviewer, "
            "reviewed_at FROM app.human_reviews WHERE run_id = %s ORDER BY review_id",
            (run_id,),
        )
        return run

    def log_lines(self, log_ids: list[int]) -> list[dict]:
        """Original (masked) log lines, for showing evidence and quarantined text to humans."""
        return self._dicts(
            "SELECT log_id, ts, service_id AS service, level, error_code, message "
            "FROM app.log_events WHERE log_id = ANY(%s) ORDER BY ts",
            (log_ids,),
        )
