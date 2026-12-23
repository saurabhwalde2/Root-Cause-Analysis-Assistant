"""Database access for the application role (rca_app): runs, steps, tool and LLM calls, cache.

All SQL is fixed and parameterised. Each method borrows an autocommit connection from the
`connect` factory (a pool), so a failing run never leaves a half-written transaction behind.
Writes that must land together go inside `transaction()`: every method called in the block on
the same thread shares one connection, and the block commits once at the end.
Reads return plain dicts keyed by column name (or by the column's SQL alias).
"""

import dataclasses
import json
import threading
import uuid
from collections.abc import Callable, Iterator
from contextlib import AbstractContextManager, contextmanager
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
        # One Repository serves every run worker, so the open transaction is per thread.
        self._local = threading.local()

    @contextmanager
    def transaction(self) -> Iterator[None]:
        """Run the repository calls made in the block on this thread as one transaction.

        Commits when the block ends and rolls back if it raises. A nested call joins the
        transaction already open.
        """
        if getattr(self._local, "conn", None) is not None:
            yield
            return
        with self._connect() as conn, conn.transaction():
            self._local.conn = conn
            try:
                yield
            finally:
                self._local.conn = None

    @contextmanager
    def _connection(self) -> Iterator[psycopg.Connection]:
        """The open transaction's connection on this thread, else a fresh pooled one."""
        conn = getattr(self._local, "conn", None)
        if conn is not None:
            yield conn
            return
        with self._connect() as conn:
            yield conn

    def _exec(self, sql: str, params: Any = None) -> list[tuple]:
        """Run one statement; return its rows as tuples (empty for statements without rows)."""
        with self._connection() as conn:
            cursor = conn.execute(sql, params)
            return cursor.fetchall() if cursor.description else []

    def _dicts(self, sql: str, params: Any = None) -> list[dict[str, Any]]:
        """Run one query; return its rows as dicts keyed by column name."""
        with self._connection() as conn, conn.cursor(row_factory=dict_row) as cursor:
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
        step_verdicts: list[dict] | None = None,
    ) -> None:
        """Record a human review of a run, with its per-step verdicts, in one transaction.

        Each verdict is a dict with `order`, `verdict` and `note`.
        """
        with self.transaction():
            rows = self._exec(
                "INSERT INTO app.human_reviews (run_id, decision, corrected_category, "
                "corrected_origin, comments, reviewer) VALUES (%s, %s, %s, %s, %s, %s) "
                "RETURNING review_id",
                (run_id, decision, category, origin, comments, reviewer),
            )
            for verdict in step_verdicts or []:
                self._exec(
                    "INSERT INTO app.review_step_verdicts (review_id, step_order, verdict, note) "
                    "VALUES (%s, %s, %s, %s)",
                    (rows[0][0], verdict["order"], verdict["verdict"], verdict.get("note")),
                )

    def has_review_step(self, run_id: str) -> bool:
        """True if the run's human_review step is stored, i.e. its review was recorded."""
        rows = self._exec(
            "SELECT 1 FROM app.agent_steps WHERE run_id = %s AND agent_name = 'human_review' "
            "LIMIT 1",
            (run_id,),
        )
        return bool(rows)

    def sweep_orphans(self, run_mode: str, older_than_s: int) -> int:
        """Fail every 'running' run of `run_mode`, and those of other modes past `older_than_s`."""
        rows = self._exec(
            "UPDATE app.analysis_runs SET status = 'failed', finished_at = now(), "
            "error = 'interrupted by restart' WHERE status = 'running' "
            "AND (run_mode = %s OR started_at < now() - make_interval(secs => %s)) "
            "RETURNING run_id",
            (run_mode, older_than_s),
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
    # In these, `viewer` is a member's username: only incidents they created or are assigned to
    # come back. None means everything, for leads and for jobs that are not a person.
    def list_incidents(
        self,
        limit: int | None = None,
        offset: int = 0,
        viewer: str | None = None,
        assigned_to: str | None = None,
    ) -> list[dict]:
        """Incidents oldest first: `limit` of them after skipping `offset` (all if no limit).

        Only those `viewer` may see and, if given, those assigned to `assigned_to`.
        """
        return self._dicts(
            "SELECT incident_id, title, symptom, severity, reported_at, affected_services, "
            "status, created_by, assigned_to FROM app.incidents "
            "WHERE (%(viewer)s::text IS NULL OR %(viewer)s IN (created_by, assigned_to)) "
            "AND (%(assigned_to)s::text IS NULL OR assigned_to = %(assigned_to)s) "
            "ORDER BY reported_at, incident_id LIMIT %(limit)s OFFSET %(offset)s",
            {"viewer": viewer, "assigned_to": assigned_to, "limit": limit, "offset": offset},
        )

    def count_incidents(self, viewer: str | None = None, assigned_to: str | None = None) -> int:
        """How many incidents `list_incidents` has for the same `viewer` and `assigned_to`."""
        return self._exec(
            "SELECT count(*) FROM app.incidents "
            "WHERE (%(viewer)s::text IS NULL OR %(viewer)s IN (created_by, assigned_to)) "
            "AND (%(assigned_to)s::text IS NULL OR assigned_to = %(assigned_to)s)",
            {"viewer": viewer, "assigned_to": assigned_to},
        )[0][0]

    def incident_overview(self, run_mode: str, viewer: str | None = None) -> list[dict]:
        """Incidents, oldest first, with their latest `run_mode` run, report and review.

        Run, report and review columns are null for an incident with no such run.
        """
        return self._dicts(
            "SELECT i.incident_id, i.title, i.severity, i.reported_at, "
            "r.run_id::text AS run_id, r.status AS run_status, r.started_at, r.finished_at, "
            "rep.root_cause_category, rep.origin_service, rep.confidence, rep.needs_review, "
            "hr.decision AS review_decision, hr.corrected_category, hr.corrected_origin, "
            "hr.reviewed_at, i.status AS incident_status, i.status_changed_at, i.assigned_to "
            "FROM app.incidents i "
            "LEFT JOIN LATERAL (SELECT run_id, status, started_at, finished_at "
            "  FROM app.analysis_runs WHERE incident_id = i.incident_id "
            "  AND run_mode = %(run_mode)s "
            "  ORDER BY started_at DESC LIMIT 1) r ON true "
            "LEFT JOIN app.rca_reports rep ON rep.run_id = r.run_id "
            "LEFT JOIN LATERAL (SELECT decision, corrected_category, corrected_origin, "
            "  reviewed_at "
            "  FROM app.human_reviews WHERE run_id = r.run_id "
            "  ORDER BY reviewed_at DESC, review_id DESC LIMIT 1) hr ON true "
            "WHERE %(viewer)s::text IS NULL OR %(viewer)s IN (i.created_by, i.assigned_to) "
            "ORDER BY i.reported_at, i.incident_id",
            {"run_mode": run_mode, "viewer": viewer},
        )

    def latest_run_id(self, incident_id: str, run_mode: str) -> str | None:
        """The run `incident_overview` shows for this incident, or None if it has no such run."""
        rows = self._dicts(
            "SELECT run_id::text AS run_id FROM app.analysis_runs "
            "WHERE incident_id = %s AND run_mode = %s ORDER BY started_at DESC LIMIT 1",
            (incident_id, run_mode),
        )
        return rows[0]["run_id"] if rows else None

    def run_incident(self, run_id: str) -> str | None:
        """The incident a run belongs to, or None for an unknown run."""
        rows = self._dicts("SELECT incident_id FROM app.analysis_runs WHERE run_id = %s", (run_id,))
        return rows[0]["incident_id"] if rows else None

    def get_incident(self, incident_id: str) -> dict | None:
        """One incident row, or None."""
        rows = self._dicts(
            "SELECT incident_id, title, symptom, severity, reported_at, affected_services, "
            "status, status_version, status_changed_at, created_by, assigned_to "
            "FROM app.incidents WHERE incident_id = %s",
            (incident_id,),
        )
        return rows[0] if rows else None

    def change_status(
        self,
        incident_id: str,
        version: int,
        to_status: str,
        comment: str | None,
        verified_check: str | None,
        changed_by: str,
    ) -> str | None:
        """Move an incident to `to_status` and record the change, in one transaction.

        Returns the status it had, or None (and writes nothing) if its status_version is no
        longer `version`, i.e. someone changed it since the caller read it.
        """
        with self.transaction():
            rows = self._exec(
                "SELECT status, status_version FROM app.incidents WHERE incident_id = %s "
                "FOR UPDATE",
                (incident_id,),
            )
            if not rows or rows[0][1] != version:
                return None
            from_status = rows[0][0]
            self._exec(
                "UPDATE app.incidents SET status = %s, status_version = status_version + 1, "
                "status_changed_at = now() WHERE incident_id = %s",
                (to_status, incident_id),
            )
            self._exec(
                "INSERT INTO app.incident_status_events (incident_id, from_status, to_status, "
                "comment, verified_check, changed_by) VALUES (%s, %s, %s, %s, %s, %s)",
                (incident_id, from_status, to_status, comment, verified_check, changed_by),
            )
        return from_status

    def status_history(self, incident_id: str) -> list[dict]:
        """Every status change of an incident, oldest first."""
        return self._dicts(
            "SELECT from_status, to_status, comment, verified_check, changed_by, changed_at "
            "FROM app.incident_status_events WHERE incident_id = %s "
            "ORDER BY changed_at, event_id",
            (incident_id,),
        )

    def create_kb_draft(self, draft: dict) -> int:
        """Store a (masked) known-problem draft; return its ID."""
        rows = self._exec(
            "INSERT INTO app.kb_drafts (incident_id, title, category, origin_service, "
            "error_codes, symptoms, cause, fix, verification, created_by) VALUES "
            "(%(incident_id)s, %(title)s, %(category)s, %(origin_service)s, %(error_codes)s, "
            "%(symptoms)s, %(cause)s, %(fix)s, %(verification)s, %(created_by)s) "
            "RETURNING draft_id",
            draft,
        )
        return rows[0][0]

    def open_kb_draft(self, incident_id: str) -> int | None:
        """The ID of the incident's draft that is still waiting or approved, if any."""
        rows = self._exec(
            "SELECT draft_id FROM app.kb_drafts WHERE incident_id = %s "
            "AND status IN ('draft', 'approved') LIMIT 1",
            (incident_id,),
        )
        return rows[0][0] if rows else None

    def get_kb_draft(self, draft_id: int) -> dict | None:
        """One draft, or None."""
        rows = self._dicts(
            "SELECT draft_id, incident_id, title, category, origin_service, error_codes, symptoms, "
            "cause, fix, verification, status, created_by, created_at, decided_by, decided_at, "
            "published_doc_id, published_at FROM app.kb_drafts "
            "WHERE draft_id = %s",
            (draft_id,),
        )
        return rows[0] if rows else None

    def list_kb_drafts(
        self,
        status: str | None = None,
        limit: int = 100,
        viewer: str | None = None,
        offset: int = 0,
        incident_id: str | None = None,
    ) -> list[dict]:
        """A page of the drafts, newest first, optionally only one `status` or incident.

        A member gets the drafts of the incidents they may see, and every published one.
        """
        return self._dicts(
            "SELECT draft_id, incident_id, title, category, origin_service, error_codes, symptoms, "
            "cause, fix, verification, status, created_by, created_at, decided_by, decided_at, "
            "published_doc_id, published_at FROM app.kb_drafts d "
            "WHERE (%(status)s::text IS NULL OR status = %(status)s) "
            "AND (%(incident_id)s::text IS NULL OR incident_id = %(incident_id)s) "
            "AND (%(viewer)s::text IS NULL OR status = 'published' OR EXISTS ("
            "  SELECT 1 FROM app.incidents i WHERE i.incident_id = d.incident_id "
            "  AND %(viewer)s IN (i.created_by, i.assigned_to))) "
            "ORDER BY created_at DESC, draft_id DESC LIMIT %(limit)s OFFSET %(offset)s",
            {
                "status": status,
                "incident_id": incident_id,
                "viewer": viewer,
                "limit": limit,
                "offset": offset,
            },
        )

    def count_kb_drafts(
        self, status: str | None = None, viewer: str | None = None, incident_id: str | None = None
    ) -> int:
        """How many drafts `list_kb_drafts` has for the same choices."""
        return self._exec(
            "SELECT count(*) FROM app.kb_drafts d "
            "WHERE (%(status)s::text IS NULL OR status = %(status)s) "
            "AND (%(incident_id)s::text IS NULL OR incident_id = %(incident_id)s) "
            "AND (%(viewer)s::text IS NULL OR status = 'published' OR EXISTS ("
            "  SELECT 1 FROM app.incidents i WHERE i.incident_id = d.incident_id "
            "  AND %(viewer)s IN (i.created_by, i.assigned_to)))",
            {"status": status, "incident_id": incident_id, "viewer": viewer},
        )[0][0]

    def decide_kb_draft(self, draft_id: int, to_status: str, decided_by: str) -> bool:
        """Approve or reject a draft that is still waiting; False if it was already decided."""
        rows = self._exec(
            "UPDATE app.kb_drafts SET status = %s, decided_by = %s, decided_at = now() "
            "WHERE draft_id = %s AND status = 'draft' RETURNING draft_id",
            (to_status, decided_by, draft_id),
        )
        return bool(rows)

    def create_incident(self, incident: dict, created_by: str | None = None) -> None:
        """Insert a (masked) incident; `created_by` is the username of whoever added it."""
        self._exec(
            "INSERT INTO app.incidents (incident_id, title, reported_at, severity, symptom, "
            "affected_services, created_by) VALUES (%(incident_id)s, %(title)s, %(reported_at)s, "
            "%(severity)s, %(symptom)s, %(affected_services)s, %(created_by)s)",
            {**incident, "created_by": created_by},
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
            "SELECT h.decision, h.corrected_category, h.corrected_origin, h.comments, h.reviewer, "
            "h.reviewed_at, COALESCE((SELECT jsonb_agg(jsonb_build_object('order', v.step_order, "
            "'verdict', v.verdict, 'note', v.note) ORDER BY v.step_order) "
            "FROM app.review_step_verdicts v WHERE v.review_id = h.review_id), '[]'::jsonb) "
            "AS step_verdicts FROM app.human_reviews h WHERE h.run_id = %s ORDER BY h.review_id",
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

    def assign(self, incident_id: str, assigned_to: str | None, assigned_by: str) -> bool:
        """Assign an incident (None: to nobody) and record who did it, in one transaction.

        False, and nothing is written, if `assigned_to` is not an active account.
        """
        with self.transaction():
            if assigned_to is not None and not self._exec(
                "SELECT 1 FROM app.users WHERE username = %s AND active", (assigned_to,)
            ):
                return False
            changed = self._exec(
                "UPDATE app.incidents SET assigned_to = %(to)s WHERE incident_id = %(id)s "
                "AND assigned_to IS DISTINCT FROM %(to)s RETURNING 1",
                {"to": assigned_to, "id": incident_id},
            )
            if changed:
                self._exec(
                    "INSERT INTO app.incident_assignments (incident_id, assigned_to, assigned_by) "
                    "VALUES (%s, %s, %s)",
                    (incident_id, assigned_to, assigned_by),
                )
        return True

    def new_assignments(self, username: str) -> list[dict]:
        """Incidents someone else gave `username` that they have not opened yet, newest first."""
        return self._dicts(
            "SELECT i.incident_id, i.title, a.assigned_by FROM app.incidents i "
            "JOIN LATERAL (SELECT assignment_id, assigned_by, seen_at "
            "  FROM app.incident_assignments WHERE incident_id = i.incident_id "
            "  ORDER BY assignment_id DESC LIMIT 1) a ON true "
            "WHERE i.assigned_to = %(name)s AND a.seen_at IS NULL AND a.assigned_by <> %(name)s "
            "ORDER BY a.assignment_id DESC",
            {"name": username},
        )

    def mark_assignment_seen(self, incident_id: str, username: str) -> None:
        """Record that `username` opened an incident assigned to them; no effect the next time."""
        self._exec(
            "UPDATE app.incident_assignments SET seen_at = now() "
            "WHERE incident_id = %s AND assigned_to = %s AND seen_at IS NULL",
            (incident_id, username),
        )

    # ------------------------------------------------------------------ accounts
    def create_user(self, username: str, password_hash: str) -> bool:
        """Add an account as a member; False if the username is taken."""
        rows = self._exec(
            "INSERT INTO app.users (username, password_hash) VALUES (%s, %s) "
            "ON CONFLICT DO NOTHING RETURNING 1",
            (username, password_hash),
        )
        return bool(rows)

    def password_hash(self, username: str) -> str | None:
        """The stored hash of an active account, or None."""
        rows = self._exec(
            "SELECT password_hash FROM app.users WHERE username = %s AND active", (username,)
        )
        return rows[0][0] if rows else None

    def set_password(self, username: str, password_hash: str, keep: str | None = None) -> bool:
        """Replace a password and end the account's sessions, except the one whose hash is `keep`.

        False if there is no such account.
        """
        with self.transaction():
            rows = self._exec(
                "UPDATE app.users SET password_hash = %s WHERE username = %s RETURNING 1",
                (password_hash, username),
            )
            self._exec(
                "DELETE FROM app.sessions WHERE username = %s "
                "AND token_hash IS DISTINCT FROM %s::text",
                (username, keep),
            )
        return bool(rows)

    def list_users(self) -> list[dict]:
        """Every account by name, without its password hash."""
        return self._dicts(
            "SELECT username, role, active, created_at FROM app.users ORDER BY username"
        )

    def change_user(self, username: str, role: str | None, active: bool | None) -> bool:
        """Set the role, the active flag or both; switching off ends the account's sessions.

        False, and nothing is written, if it would leave no active lead. An unknown username
        changes nothing.
        """
        with self.transaction():
            # Locked in one order, so two leads demoting each other cannot both succeed.
            leads = self._exec(
                "SELECT username FROM app.users WHERE role = 'lead' AND active "
                "ORDER BY username FOR UPDATE"
            )
            stops_leading = role == "member" or active is False
            if stops_leading and [row[0] for row in leads] == [username]:
                return False
            self._exec(
                "UPDATE app.users SET role = coalesce(%s, role), active = coalesce(%s, active) "
                "WHERE username = %s",
                (role, active, username),
            )
            if active is False:
                self._exec("DELETE FROM app.sessions WHERE username = %s", (username,))
        return True

    def start_session(self, token_hash: str, username: str, hours: int) -> bool:
        """Store a sign-in and drop the expired ones; False if the account was switched off."""
        self._exec("DELETE FROM app.sessions WHERE expires_at <= now()")
        rows = self._exec(
            "INSERT INTO app.sessions (token_hash, username, expires_at) "
            "SELECT %s, username, now() + make_interval(hours => %s) FROM app.users "
            "WHERE username = %s AND active RETURNING 1",
            (token_hash, hours, username),
        )
        return bool(rows)

    def session_user(self, token_hash: str) -> dict | None:
        """The username and role behind a sign-in that is still valid, or None."""
        rows = self._dicts(
            "SELECT u.username, u.role FROM app.sessions s JOIN app.users u USING (username) "
            "WHERE s.token_hash = %s AND s.expires_at > now() AND u.active",
            (token_hash,),
        )
        return rows[0] if rows else None

    def end_session(self, token_hash: str) -> None:
        """Forget a sign-in."""
        self._exec("DELETE FROM app.sessions WHERE token_hash = %s", (token_hash,))
