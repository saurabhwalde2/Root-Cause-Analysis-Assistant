"""Use-cases behind the API: start a run, follow it, review it, manage incidents.

Runs execute on a small thread pool so POST /analyze returns at once (202) and the UI polls.
A paused run (human review) is resumed with Command(resume=...). A review of a run that has
already finished is simply recorded, so "Approve" works on every report.
"""

import logging
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime, timedelta
from typing import Any
from zoneinfo import ZoneInfo

import psycopg
from pydantic import ValidationError

from rca.agents.intake import build_incident
from rca.orchestration.graph import build_graph, resume_with, run_config
from rca.orchestration.nodes import NodeFailed
from rca.privacy.masking import mask_text
from rca.schemas.api import IncidentCreate
from rca.schemas.state import Budget, HumanReview, RCAState
from rca.services.deps import Deps
from rca.services.references import describe

log = logging.getLogger(__name__)
PACIFIC = ZoneInfo("America/Los_Angeles")
IST = ZoneInfo("Asia/Kolkata")


class NotFound(LookupError):
    """The incident or run does not exist (HTTP 404)."""


class Conflict(RuntimeError):
    """The request clashes with the current state, e.g. a duplicate incident (HTTP 409)."""


class InvalidInput(ValueError):
    """The request passed validation but cannot be stored as given (HTTP 422)."""


class RCAService:
    """Use-cases behind the API, running analyses on a small thread pool."""

    def __init__(
        self, deps: Deps, checkpointer: Any, workers: int = 2, default_run_mode: str = "demo"
    ) -> None:
        """Compile the graph and start `workers` threads for runs."""
        self.deps = deps
        self.default_run_mode = default_run_mode
        self.graph = build_graph(deps, checkpointer)
        self._pool = ThreadPoolExecutor(max_workers=workers, thread_name_prefix="rca-run")
        self._live: set[str] = set()  # runs this process has queued or is running
        self._live_by_incident: dict[str, str] = {}  # incident ID -> its live run
        self._live_lock = threading.Lock()
        # The API is one process, so a process lock is enough to apply one review at a time.
        self._review_lock = threading.Lock()

    # ------------------------------------------------------------------ incidents
    def list_incidents(self) -> list[dict]:
        """Every stored incident, oldest first."""
        return self.deps.repo.list_incidents()

    def create_incident(self, incident: dict) -> dict:
        """Store a new incident and return it; its free text is masked before it is stored.

        Raises InvalidInput if masking pushes the text over its length limit, and Conflict if
        the incident ID is taken.
        """
        masked = {
            **incident,
            "title": self._mask(incident["title"]),
            "symptom": self._mask(incident["symptom"]),
        }
        # A placeholder can be longer than what it replaces, and the database checks the same
        # limits on the masked text, so the masked text is checked again here.
        try:
            IncidentCreate.model_validate(masked)
        except ValidationError:
            raise InvalidInput(
                "the title or symptom is too long once personal data is masked; shorten it"
            ) from None
        if self.deps.repo.get_incident(incident["incident_id"]):
            raise Conflict(f"{incident['incident_id']} already exists")
        try:
            self.deps.repo.create_incident(masked)
        except psycopg.errors.UniqueViolation:  # created by another request since the check
            raise Conflict(f"{incident['incident_id']} already exists") from None
        return masked

    def _mask(self, text: str) -> str:
        """`text` with personal data and secrets replaced by keyed-hash placeholders."""
        return mask_text(text, self.deps.settings.require("pseudonym_secret").encode())[0]

    # ------------------------------------------------------------------ runs
    def start_run(self, incident_id: str, run_mode: str | None = None, wait: bool = False) -> str:
        """Start an analysis and return its run ID; `wait=True` runs it in this thread.

        If this process already has a run queued or running for the incident, that run's ID
        is returned and nothing new starts, so repeated clicks do not spend the quota again.
        """
        run_mode = run_mode or self.default_run_mode
        row = self.deps.repo.get_incident(incident_id)
        if row is None:
            raise NotFound(f"incident {incident_id} not found")
        settings = self.deps.settings
        incident = build_incident(row, settings)  # before the run is registered: it can raise
        # The check and the insert share the lock, so two requests cannot both start a run.
        with self._live_lock:
            live = self._live_by_incident.get(incident_id)
            if live:
                log.info("run already in progress for %s", incident_id, extra={"run_id": live})
                return live
            run_id = self.deps.repo.start_run(incident_id, run_mode, settings.llm_model_default)
            self._live.add(run_id)
            self._live_by_incident[incident_id] = run_id
        initial = RCAState(
            run_id=run_id,
            run_mode=run_mode,
            deadline_at=0.0,  # set by _execute when a worker starts the run
            incident=incident,
            budget=Budget(
                max_llm_calls=settings.llm_max_calls_per_run if self.deps.gateway else 0,
                max_tokens=settings.llm_max_tokens_per_run,
            ),
        )
        log.info("run started for %s (%s)", incident_id, run_mode, extra={"run_id": run_id})
        if wait:
            self._execute(initial)
        else:
            self._pool.submit(self._execute, initial)
        return run_id

    def _execute(self, initial: RCAState) -> None:
        """Run the graph to completion or to the review pause; never raises."""
        # The clock starts now, not when the run was queued: a run that waited for a worker
        # would otherwise start with part of its time gone and fall back to the evidence-only
        # report.
        deadline_at = time.time() + self.deps.settings.run_deadline_s
        initial = initial.model_copy(update={"deadline_at": deadline_at})
        incident_id = initial.incident.incident_id
        try:
            self._run_graph(initial)
        finally:
            with self._live_lock:
                self._live.discard(initial.run_id)
                if self._live_by_incident.get(incident_id) == initial.run_id:
                    del self._live_by_incident[incident_id]

    def _run_graph(self, initial: RCAState) -> None:
        """Invoke the graph and record how the run ended."""
        run_id = initial.run_id
        try:
            result = self.graph.invoke(initial, run_config(run_id))
        except NodeFailed as exc:
            self._fail(run_id, str(exc))
            return
        except Exception as exc:  # anything else: never leave a run hanging
            log.exception("run crashed", extra={"run_id": run_id})
            self._fail(run_id, f"unexpected error: {type(exc).__name__}")
            return
        if "__interrupt__" in result:  # paused for review: record the analysis totals now
            report = result.get("report")
            self.deps.repo.finish_run(
                run_id,
                "awaiting_review",
                self.deps.settings.llm_model_fallback,
                deterministic=bool(report and report.deterministic),
            )
            log.info("run paused for review", extra={"run_id": run_id})
        else:
            log.info("run completed", extra={"run_id": run_id})

    def _fail(self, run_id: str, reason: str) -> None:
        """Mark the run failed with a readable reason (the API shows it as is)."""
        log.warning("run failed: %s", reason[:200], extra={"run_id": run_id})
        self.deps.repo.finish_run(
            run_id,
            "failed",
            self.deps.settings.llm_model_fallback,
            deterministic=False,
            error=reason[:500],
        )

    def get_run(self, run_id: str) -> dict:
        """The stored run, with what its references mean; a paused run also says why it waits."""
        run = self.deps.repo.get_run(run_id)
        if run is None:
            raise NotFound(f"run {run_id} not found")
        if run["status"] == "running" and self._abandoned(run_id, run["started_at"]):
            self.deps.repo.fail_orphan(run_id, self._orphan_age_s())
            run = self.deps.repo.get_run(run_id) or run
        run["review_reasons"] = []
        # What each cited ID means, once the run has stopped (it is polled while running).
        run["references"] = (
            {} if run["status"] == "running" else describe(run, self.deps.repo.log_lines)
        )
        if run["status"] == "awaiting_review":
            snapshot = self.graph.get_state(run_config(run_id))
            for pending in snapshot.interrupts:
                run["review_reasons"] += pending.value.get("reasons", [])
        return run

    def _orphan_age_s(self) -> int:
        """Age after which a 'running' run cannot still be alive: the deadline plus a grace."""
        settings = self.deps.settings
        return settings.run_deadline_s + settings.run_orphan_grace_s

    def _abandoned(self, run_id: str, started_at: datetime) -> bool:
        """True if a 'running' run has no live process behind it.

        A restart only sweeps runs already past their deadline, so a run cut off half-way
        stays 'running' until something looks again; reading it is that moment. A run this
        process has queued or is running is alive however old it is (it may have waited for a
        worker); any other run is dead once it is past its deadline plus the grace period.
        """
        with self._live_lock:
            if run_id in self._live:
                return False
        return datetime.now(UTC) - started_at > timedelta(seconds=self._orphan_age_s())

    def review(self, run_id: str, review: HumanReview) -> dict:
        """Resume a paused run with the review, or just record it if the run has finished.

        The comment is masked first, so neither the review table nor the checkpoint holds it
        raw. Raises InvalidInput if masking makes it too long, NotFound for an unknown run and
        Conflict for a run that cannot be reviewed now.
        """
        if review.comments:
            masked = review.model_dump() | {"comments": self._mask(review.comments)}
            try:
                review = HumanReview.model_validate(masked)
            except ValidationError:
                raise InvalidInput(
                    "the comment is too long once personal data is masked; shorten it"
                ) from None
        # Without the lock, two clicks both read "awaiting_review" and both resume the run,
        # which stores two reviews and finalizes the run twice.
        with self._review_lock:
            run = self.get_run(run_id)
            if _repeats_latest_review(run, review):
                return run  # a repeated click: this decision is already stored
            if run["status"] == "awaiting_review":
                try:
                    resume = resume_with(review.model_dump(mode="json"))
                    self.graph.invoke(resume, run_config(run_id))
                except NodeFailed as exc:
                    self._fail(run_id, str(exc))
            elif run["status"] == "completed":
                self.deps.repo.insert_review(
                    run_id,
                    review.decision,
                    review.corrected_category.value if review.corrected_category else None,
                    review.corrected_origin.value if review.corrected_origin else None,
                    review.comments,
                    review.reviewer,
                )
            else:
                raise Conflict(f"run {run_id} is {run['status']}; it cannot be reviewed now")
        return self.get_run(run_id)

    def sweep_orphans(self) -> int:
        """Fail runs a previous process left running; return how many."""
        failed = self.deps.repo.sweep_orphans(self.deps.settings.run_deadline_s)
        if failed:
            log.warning("marked %d interrupted run(s) as failed", failed)
        return failed

    def quota(self) -> dict:
        """Today's free-tier requests per model, and when the quota day resets."""
        settings = self.deps.settings
        limit = int(settings.llm_rpd * settings.llm_rpd_stop_fraction)
        models = dict.fromkeys([settings.llm_model_default, settings.llm_model_fallback])
        used = {model: self.deps.repo.requests_today(model) for model in models}
        now_pt = datetime.now(PACIFIC)
        reset = (now_pt + timedelta(days=1)).replace(hour=0, minute=0, second=0, microsecond=0)
        return {
            "llm_enabled": self.deps.gateway is not None,
            "limit_per_model": limit,
            "used": used,
            "left": {model: max(0, limit - count) for model, count in used.items()},
            "resets_at_ist": reset.astimezone(IST).strftime("%Y-%m-%d %H:%M IST"),
            "checked_at": datetime.now(UTC).isoformat(),
        }

    def evidence_lines(self, run: dict) -> list[dict]:
        """Original log lines behind the report's log references (shown as plain text in the UI)."""
        report = run.get("report") or {}
        refs = report.get("evidence_refs", [])
        log_ids = [int(ref.removeprefix("log:")) for ref in refs if ref.startswith("log:")]
        return self.deps.repo.log_lines(log_ids) if log_ids else []

    def shutdown(self) -> None:
        """Stop taking runs; runs in progress are abandoned."""
        self._pool.shutdown(wait=False, cancel_futures=True)


def _repeats_latest_review(run: dict, review: HumanReview) -> bool:
    """True if the run's latest stored review is exactly this decision (a repeated click)."""
    stored = run.get("reviews") or []
    wanted = review.model_dump(mode="json")
    return bool(stored) and all(stored[-1].get(key) == value for key, value in wanted.items())
