"""Writes for the application role (rca_app): runs, steps, tool calls, LLM calls, cache.

All SQL is fixed and parameterised. Each method opens a short autocommit connection from the
`connect` factory, so a failing run never leaves a half-written transaction behind.
"""

import json
import uuid
from collections.abc import Callable
from contextlib import AbstractContextManager
from dataclasses import dataclass
from typing import Any

import psycopg
from psycopg.types.json import Jsonb

Connect = Callable[[], AbstractContextManager[psycopg.Connection]]


@dataclass
class LLMCallRecord:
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
    def __init__(self, connect: Connect) -> None:
        self._connect = connect

    def _exec(self, sql: str, params: Any = None) -> list[tuple]:
        with self._connect() as conn:
            cur = conn.execute(sql, params)
            return cur.fetchall() if cur.description else []

    # ------------------------------------------------------------------ runs and steps
    def start_run(self, incident_id: str, run_mode: str = "demo", model: str | None = None) -> str:
        run_id = str(uuid.uuid4())
        self._exec(
            "INSERT INTO app.analysis_runs (run_id, incident_id, run_mode, status, model_name) "
            "VALUES (%s, %s, %s, 'running', %s)",
            (run_id, incident_id, run_mode, model),
        )
        return run_id

    def start_step(self, run_id: str, agent_name: str, reason: str | None = None) -> int:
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
        if step_id is None:
            return
        self._exec(
            "INSERT INTO app.tool_calls (step_id, tool_name, args, rows_returned, allowed, "
            "duration_ms, error) VALUES (%s, %s, %s, %s, %s, %s, %s)",
            (
                step_id,
                tool_name,
                Jsonb(json.loads(json.dumps(args, default=str))),
                rows,
                allowed,
                duration_ms,
                error,
            ),
        )

    def record_llm_call(self, r: LLMCallRecord) -> None:
        self._exec(
            "INSERT INTO app.llm_calls (run_id, agent_name, task, model, attempt, cached, "
            "valid_first_try, repaired, tokens_in, tokens_out, tokens_thinking, latency_ms, "
            "wait_ms, error) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)",
            (
                r.run_id,
                r.agent_name,
                r.task,
                r.model,
                r.attempt,
                r.cached,
                r.valid_first_try,
                r.repaired,
                r.tokens_in,
                r.tokens_out,
                r.tokens_thinking,
                r.latency_ms,
                r.wait_ms,
                r.error,
            ),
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
        rows = self._exec(
            "UPDATE app.llm_cache SET hits = hits + 1 WHERE cache_key = %s RETURNING response",
            (key,),
        )
        return rows[0][0] if rows else None

    def cache_put(
        self, key: str, model: str, response: dict, tokens_in: int, tokens_out: int
    ) -> None:
        self._exec(
            "INSERT INTO app.llm_cache (cache_key, model, response, tokens_in, tokens_out) "
            "VALUES (%s, %s, %s, %s, %s) ON CONFLICT (cache_key) DO NOTHING",
            (key, model, Jsonb(response), tokens_in, tokens_out),
        )

    # ------------------------------------------------------------------ run lifecycle
    def set_status(self, run_id: str, status: str, error: str | None = None) -> None:
        self._exec(
            "UPDATE app.analysis_runs SET status = %s, error = COALESCE(%s, error) "
            "WHERE run_id = %s",
            (status, error, run_id),
        )

    def finish_run(
        self,
        run_id: str,
        status: str,
        fallback_model: str,
        deterministic: bool,
        error: str | None = None,
    ) -> None:
        """Close a run: status, wall-clock latency and the totals from app.llm_calls."""
        self._exec(
            """
            UPDATE app.analysis_runs r SET
              status = %(status)s, error = COALESCE(%(error)s, r.error),
              finished_at = now(),
              latency_ms = (extract(epoch FROM now() - r.started_at) * 1000)::int,
              used_fallback = c.fb, deterministic = %(det)s,
              llm_calls = c.calls, tokens_in = c.tin, tokens_out = c.tout,
              tokens_thinking = c.tth, rate_limit_wait_ms = c.wait
            FROM (SELECT count(*) FILTER (WHERE error IS NULL) AS calls,
                         COALESCE(sum(tokens_in), 0) AS tin, COALESCE(sum(tokens_out), 0) AS tout,
                         COALESCE(sum(tokens_thinking), 0) AS tth,
                         COALESCE(sum(wait_ms), 0) AS wait,
                         COALESCE(bool_or(model = %(fb)s AND error IS NULL
                                          AND NOT cached), false) AS fb
                  FROM app.llm_calls WHERE run_id = %(run)s) c
            WHERE r.run_id = %(run)s
            """,
            {
                "status": status,
                "error": error,
                "fb": fallback_model,
                "det": deterministic,
                "run": run_id,
            },
        )

    def save_report(self, run_id: str, report: dict, needs_review: bool) -> None:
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
                Jsonb(
                    {
                        "fix": report.get("recommended_fix", []),
                        "verification": report.get("verification_steps", []),
                    }
                ),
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

    # ------------------------------------------------------------------ reads for the API
    def list_incidents(self) -> list[dict]:
        keys = ("incident_id", "title", "severity", "reported_at", "affected_services")
        rows = self._exec(
            "SELECT incident_id, title, severity, reported_at, affected_services "
            "FROM app.incidents ORDER BY reported_at"
        )
        return [dict(zip(keys, r, strict=True)) for r in rows]

    def get_incident(self, incident_id: str) -> dict | None:
        keys = ("incident_id", "title", "symptom", "severity", "reported_at", "affected_services")
        rows = self._exec(
            "SELECT incident_id, title, symptom, severity, reported_at, affected_services "
            "FROM app.incidents WHERE incident_id = %s",
            (incident_id,),
        )
        return dict(zip(keys, rows[0], strict=True)) if rows else None

    def create_incident(self, inc: dict) -> None:
        self._exec(
            "INSERT INTO app.incidents (incident_id, title, reported_at, severity, symptom, "
            "affected_services) VALUES (%s, %s, %s, %s, %s, %s)",
            (
                inc["incident_id"],
                inc["title"],
                inc["reported_at"],
                inc["severity"],
                inc["symptom"],
                inc["affected_services"],
            ),
        )

    def set_window(self, incident_id: str, start: Any, end: Any) -> None:
        self._exec(
            "UPDATE app.incidents SET window_start = %s, window_end = %s WHERE incident_id = %s",
            (start, end, incident_id),
        )

    def get_run(self, run_id: str) -> dict | None:
        keys = (
            "run_id",
            "incident_id",
            "run_mode",
            "status",
            "model_name",
            "started_at",
            "finished_at",
            "llm_calls",
            "tokens_in",
            "tokens_out",
            "tokens_thinking",
            "rate_limit_wait_ms",
            "latency_ms",
            "used_fallback",
            "deterministic",
            "error",
        )
        rows = self._exec(
            "SELECT run_id::text, incident_id, run_mode, status, model_name, started_at, "
            "finished_at, llm_calls, tokens_in, tokens_out, tokens_thinking, rate_limit_wait_ms, "
            "latency_ms, used_fallback, deterministic, error FROM app.analysis_runs "
            "WHERE run_id = %s",
            (run_id,),
        )
        if not rows:
            return None
        run = dict(zip(keys, rows[0], strict=True))
        step_keys = (
            "agent",
            "status",
            "reason",
            "llm_calls",
            "tokens_in",
            "tokens_out",
            "duration_ms",
            "error",
            "tool_calls",
            "refused_tools",
            "output",
        )
        run["steps"] = [
            dict(zip(step_keys, r, strict=True))
            for r in self._exec(
                "SELECT s.agent_name, s.status, s.reason, s.llm_calls, s.tokens_in, "
                "s.tokens_out, s.duration_ms, s.error, count(t.call_id), "
                "count(t.call_id) FILTER (WHERE NOT t.allowed), s.output "
                "FROM app.agent_steps s LEFT JOIN app.tool_calls t USING (step_id) "
                "WHERE s.run_id = %s GROUP BY s.step_id ORDER BY s.step_id",
                (run_id,),
            )
        ]
        rep = self._exec(
            "SELECT report, needs_review FROM app.rca_reports WHERE run_id = %s", (run_id,)
        )
        run["report"], run["needs_review"] = (rep[0][0], rep[0][1]) if rep else (None, None)
        review_keys = (
            "decision",
            "corrected_category",
            "corrected_origin",
            "comments",
            "reviewer",
            "reviewed_at",
        )
        run["reviews"] = [
            dict(zip(review_keys, r, strict=True))
            for r in self._exec(
                "SELECT decision, corrected_category, corrected_origin, comments, reviewer, "
                "reviewed_at FROM app.human_reviews WHERE run_id = %s ORDER BY review_id",
                (run_id,),
            )
        ]
        return run

    def log_lines(self, log_ids: list[int]) -> list[dict]:
        """Original (masked) log lines, for showing evidence and quarantined text to humans."""
        keys = ("log_id", "ts", "service", "level", "error_code", "message")
        rows = self._exec(
            "SELECT log_id, ts, service_id, level, error_code, message FROM app.log_events "
            "WHERE log_id = ANY(%s) ORDER BY ts",
            (log_ids,),
        )
        return [dict(zip(keys, r, strict=True)) for r in rows]
