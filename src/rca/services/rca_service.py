"""Use-cases behind the API: start a run, follow it, review it, manage incidents.

Runs execute on a small thread pool so POST /analyze returns at once (202) and the UI polls.
A paused run (human review) is resumed with Command(resume=...). A review of a run that has
already finished is simply recorded, so "Approve" works on every report.
"""

import logging
import threading
import time
from concurrent.futures import Future, ThreadPoolExecutor
from concurrent.futures import wait as wait_for
from datetime import UTC, datetime, timedelta
from typing import Any
from zoneinfo import ZoneInfo

import psycopg
from pydantic import ValidationError

from rca.agents.intake import build_incident
from rca.db.pool import DatabaseClaim
from rca.orchestration.graph import build_graph, resume_with, run_config
from rca.orchestration.nodes import NodeFailed
from rca.privacy.masking import mask_text
from rca.schemas.api import IncidentCreate, KbDraftCreate, KbDraftDecision, StatusChange
from rca.schemas.state import Budget, HumanReview, RCAState, RunMode
from rca.services.dashboard import IST, Bucket, incident_status, summarize, trend
from rca.services.deps import Deps
from rca.services.references import describe

log = logging.getLogger(__name__)
PACIFIC = ZoneInfo("America/Los_Angeles")
STATUS_WORDS = {"open": "not fixed yet", "in_progress": "being worked on", "resolved": "fixed"}
MAX_COMMENT = 2000
MAX_VERIFIED_CHECK = 500
# How long a stopping API lets analyses finish; stop_grace_period in docker-compose.yml is longer.
SHUTDOWN_WAIT_S = 30.0
FIGURES_MAX_AGE_S = 10.0  # how often an open dashboard asks (REFRESH_SECONDS in ui/dashboard.py)


class NotFound(LookupError):
    """The incident or run does not exist (HTTP 404)."""


class Conflict(RuntimeError):
    """The request clashes with the current state, e.g. a duplicate incident (HTTP 409)."""


class Busy(RuntimeError):
    """Too many runs are queued or running to accept another (HTTP 429)."""


class InvalidInput(ValueError):
    """The request passed validation but cannot be stored as given (HTTP 422)."""


class _Figures:
    """One viewer's dashboard figures; the lock lets simultaneous requests share a count."""

    def __init__(self) -> None:
        """Not counted yet."""
        self.lock = threading.Lock()
        self.counted_at = 0.0
        self.body: dict | None = None


class RCAService:
    """Use-cases behind the API, running analyses on a small thread pool."""

    claim: DatabaseClaim | None = None  # set by the API, the only process that may hold one

    def __init__(
        self, deps: Deps, checkpointer: Any, workers: int = 2, default_run_mode: RunMode = "demo"
    ) -> None:
        """Compile the graph and start `workers` threads for runs."""
        self.deps = deps
        self.default_run_mode = default_run_mode
        self.graph = build_graph(deps, checkpointer)
        self._pool = ThreadPoolExecutor(max_workers=workers, thread_name_prefix="rca-run")
        self._futures: set[Future] = set()  # those runs' workers, for shutdown
        self._live: set[str] = set()  # runs this process has queued or is running
        self._live_by_incident: dict[str, str] = {}  # incident ID -> its live run
        self._live_lock = threading.Lock()
        # The API is one process, so a process lock is enough to apply one review at a time.
        self._review_lock = threading.Lock()
        # By viewer and bucket: never shared between viewers, who see different incidents.
        self._figures: dict[tuple[str | None, Bucket], _Figures] = {}

    # ------------------------------------------------------------------ incidents
    # `viewer` is the member asking, who gets only their own incidents; None means all of them.
    def list_incidents(
        self,
        limit: int | None = None,
        offset: int = 0,
        viewer: str | None = None,
        assigned_to: str | None = None,
    ) -> list[dict]:
        """Stored incidents, oldest first: `limit` after skipping `offset` (all if no limit)."""
        return self.deps.repo.list_incidents(limit, offset, viewer, assigned_to)

    def count_incidents(self, viewer: str | None = None, assigned_to: str | None = None) -> int:
        """How many incidents are stored."""
        return self.deps.repo.count_incidents(viewer, assigned_to)

    def get_incident(self, incident_id: str) -> dict:
        """One stored incident; raises NotFound for an unknown one."""
        incident = self.deps.repo.get_incident(incident_id)
        if incident is None:
            raise NotFound(f"incident {incident_id} not found")
        return incident

    def dashboard(
        self,
        bucket: Bucket = "day",
        limit: int | None = None,
        offset: int = 0,
        newest_first: bool = False,
        viewer: str | None = None,
    ) -> dict:
        """Incident counts by status and severity, from each incident's latest run.

        Also returns `trend`, reported and resolved incidents per `bucket` (hour or day).
        Counts and trend cover every incident; only the `incidents` rows are paged, `limit`
        after skipping `offset`, oldest first unless `newest_first`.

        Only runs of this service's run mode count, so evaluation and test runs do not move
        the numbers. Read-only: a run left 'running' by a dead process is shown as failed but
        not marked failed here.

        The figures are kept for FIGURES_MAX_AGE_S per viewer, or until something changes
        through this service. Only what another program writes, such as an import, shows late.
        """
        figures = self._figures.setdefault((viewer, bucket), _Figures())
        with figures.lock:
            now = time.monotonic()
            if figures.body is None or now - figures.counted_at >= FIGURES_MAX_AGE_S:
                figures.body = self._count(bucket, viewer)
                figures.counted_at = now
            body = figures.body
        listed = body["incidents"][::-1] if newest_first else body["incidents"]
        end = None if limit is None else offset + limit
        return {**body, "incidents": listed[offset:end]}

    def _count(self, bucket: Bucket, viewer: str | None) -> dict:
        """The dashboard's figures with every incident the viewer may see, oldest first."""
        run_mode = self.default_run_mode
        rows = self.deps.repo.incident_overview(run_mode, viewer)
        statuses = [
            incident_status(
                row,
                stale=row["run_status"] == "running"
                and self._abandoned(row["run_id"], row["started_at"]),
            )
            for row in rows
        ]
        summary = summarize(rows, statuses)
        return {
            "run_mode": run_mode,
            "bucket": bucket,
            "review_threshold": self.deps.settings.review_confidence,
            "trend": trend(
                summary["incidents"], bucket, ZoneInfo(self.deps.settings.display_timezone)
            ),
            **summary,
        }

    def _figures_changed(self) -> None:
        """Forget the saved figures; call it after the change is stored.

        A new dict, so a count that began before the change cannot be saved in it.
        """
        self._figures = {}

    def create_incident(self, incident: dict, created_by: str | None = None) -> dict:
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
            self.deps.repo.create_incident(masked, created_by)
        except psycopg.errors.UniqueViolation:  # created by another request since the check
            raise Conflict(f"{incident['incident_id']} already exists") from None
        self._figures_changed()
        return masked

    def assign(self, incident_id: str, assigned_to: str | None, assigned_by: str) -> dict:
        """Give an incident to an active account, or to nobody; return the incident.

        Raises NotFound for an unknown incident and InvalidInput for an account that does not
        exist or is switched off.
        """
        self.get_incident(incident_id)
        if not self.deps.repo.assign(incident_id, assigned_to, assigned_by):
            raise InvalidInput(f"there is no active account called {assigned_to}")
        self._figures_changed()
        log.info("incident %s assigned", incident_id)
        return self.get_incident(incident_id)

    def new_assignments(self, username: str) -> list[dict]:
        """Incidents someone else gave this person that they have not opened yet."""
        return self.deps.repo.new_assignments(username)

    def mark_assignment_seen(self, incident_id: str, username: str) -> None:
        """This person opened the incident, so it is no longer a new assignment for them."""
        self.deps.repo.mark_assignment_seen(incident_id, username)

    # ------------------------------------------------------------------ incident status
    def incident_status(self, incident_id: str) -> dict:
        """The incident's status set by engineers, its version, and every change so far."""
        row = self.deps.repo.get_incident(incident_id)
        if row is None:
            raise NotFound(f"incident {incident_id} not found")
        return {
            "incident_id": incident_id,
            "status": row["status"],
            "version": row["status_version"],
            "status_changed_at": row["status_changed_at"],
            "history": self.deps.repo.status_history(incident_id),
        }

    def change_status(self, incident_id: str, change: StatusChange, changed_by: str) -> dict:
        """Move an incident to a new status and return its status and history.

        The comment and the verified check are masked first. Marking an incident resolved
        needs the check that passed or a comment saying how recovery was confirmed, and a SEV1
        needs a comment. Raises NotFound, Conflict (same status, or changed since `version`)
        and InvalidInput (a rule above, or text too long once masked).
        """
        row = self.deps.repo.get_incident(incident_id)
        if row is None:
            raise NotFound(f"incident {incident_id} not found")
        if change.status == row["status"]:
            raise Conflict(f"{incident_id} is already marked as {STATUS_WORDS[change.status]}")
        comment = self._mask(change.comment.strip()) if change.comment else ""
        check = self._mask(change.verified_check.strip()) if change.verified_check else ""
        if len(comment) > MAX_COMMENT or len(check) > MAX_VERIFIED_CHECK:
            raise InvalidInput(
                "the note is too long once personal data is masked; please shorten it"
            )
        if change.status == "resolved":
            # The assistant never applies fixes, so "resolved" is an engineer's word that the
            # service recovered; the record says how they know.
            if not (comment or check):
                raise InvalidInput(
                    "please say how you confirmed it's fixed: choose the check you did, "
                    "or describe it in the note"
                )
            if row["severity"] == "SEV1" and not comment:
                raise InvalidInput(
                    "a critical (SEV1) incident needs a note before it is marked fixed"
                )
        from_status = self.deps.repo.change_status(
            incident_id,
            change.version,
            change.status,
            comment or None,
            check or None,
            changed_by,
        )
        if from_status is None:
            raise Conflict(
                f"someone else updated {incident_id} since you opened it; "
                "reload the page and try again"
            )
        self._figures_changed()
        log.info("incident %s: %s -> %s", incident_id, from_status, change.status)
        return self.incident_status(incident_id)

    # ------------------------------------------------------------------ learned fixes
    def create_kb_draft(self, incident_id: str, body: KbDraftCreate, created_by: str) -> dict:
        """Store a known-problem draft written from a fixed incident; return it.

        Only an incident marked fixed (resolved) can teach anything, and it can have one draft
        waiting at a time. Free text is masked before it is stored. Raises NotFound, Conflict,
        or InvalidInput if masking makes a field too long.
        """
        incident = self.deps.repo.get_incident(incident_id)
        if not incident:
            raise NotFound(f"incident {incident_id} not found")
        if incident["status"] != "resolved":
            raise Conflict(f"mark {incident_id} as fixed before saving it as a known problem")
        if self.deps.repo.open_kb_draft(incident_id):
            raise Conflict(f"{incident_id} already has a known-problem draft waiting for review")
        draft = body.model_dump(mode="json")
        for field in ("title", "symptoms", "cause", "fix", "verification"):
            if draft[field]:
                draft[field] = " ".join(self._mask(draft[field]).split())
        try:
            KbDraftCreate.model_validate(draft)
        except ValidationError:
            raise InvalidInput(
                "a field is too long once personal data is masked; shorten it"
            ) from None
        try:
            draft_id = self.deps.repo.create_kb_draft(
                {**draft, "incident_id": incident_id, "created_by": created_by}
            )
        except psycopg.errors.UniqueViolation:  # stored by another request since the check
            raise Conflict(
                f"{incident_id} already has a known-problem draft waiting for review"
            ) from None
        log.info("known-problem draft %s written from %s", draft_id, incident_id)
        return self._kb_draft(draft_id)

    def _kb_draft(self, draft_id: int) -> dict:
        """One known-problem draft; raises NotFound if there is none."""
        draft = self.deps.repo.get_kb_draft(draft_id)
        if not draft:
            raise NotFound(f"draft {draft_id} not found")
        return draft

    def list_kb_drafts(
        self,
        status: str | None = None,
        viewer: str | None = None,
        limit: int = 100,
        offset: int = 0,
        incident_id: str | None = None,
    ) -> list[dict]:
        """A page of known-problem drafts, newest first, optionally one `status` or incident."""
        return self.deps.repo.list_kb_drafts(status, limit, viewer, offset, incident_id)

    def count_kb_drafts(
        self, status: str | None = None, viewer: str | None = None, incident_id: str | None = None
    ) -> int:
        """How many drafts there are for the same choices."""
        return self.deps.repo.count_kb_drafts(status, viewer, incident_id)

    def decide_kb_draft(self, draft_id: int, decision: KbDraftDecision, decided_by: str) -> dict:
        """Approve a waiting draft for publishing, or reject it; return the draft.

        Raises NotFound for an unknown draft and Conflict if it was already decided.
        """
        draft = self._kb_draft(draft_id)
        to_status = "approved" if decision.decision == "approve" else "rejected"
        if not self.deps.repo.decide_kb_draft(draft_id, to_status, decided_by):
            raise Conflict(f"draft {draft_id} is already {draft['status']}")
        return self._kb_draft(draft_id)

    def _mask(self, text: str) -> str:
        """`text` with personal data and secrets replaced by keyed-hash placeholders."""
        return mask_text(text, self.deps.settings.require("pseudonym_secret").encode())[0]

    # ------------------------------------------------------------------ runs
    def start_run(
        self, incident_id: str, run_mode: RunMode | None = None, wait: bool = False
    ) -> str:
        """Start an analysis and return its run ID; `wait=True` runs it in this thread.

        If this process already has a run queued or running for the incident, that run's ID
        is returned and nothing new starts, so repeated clicks do not spend the quota again.
        Raises Busy when RUN_QUEUE_MAX runs are already queued or running.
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
            # The executor's queue has no bound of its own; without this, every distinct
            # incident posted would hold a run row and a checkpoint until a worker got to it.
            if len(self._live) >= settings.run_queue_max:
                raise Busy(
                    f"{len(self._live)} analyses are already queued or running; "
                    "try again in a minute"
                )
            run_id = self.deps.repo.start_run(incident_id, run_mode, settings.llm_model_default)
            self._live.add(run_id)
            self._live_by_incident[incident_id] = run_id
        self._figures_changed()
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
            future = self._pool.submit(self._execute, initial)
            self._futures.add(future)
            future.add_done_callback(self._futures.discard)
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
        except Exception:  # nobody reads the worker's result, so this log line is the only sign
            log.exception("the run's result could not be saved", extra={"run_id": initial.run_id})
        finally:
            with self._live_lock:
                self._live.discard(initial.run_id)
                if self._live_by_incident.get(incident_id) == initial.run_id:
                    del self._live_by_incident[incident_id]
            self._figures_changed()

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
            self._close_run(
                run_id, "awaiting_review", deterministic=bool(report and report.deterministic)
            )
            log.info("run paused for review", extra={"run_id": run_id})
        else:
            log.info("run completed", extra={"run_id": run_id})

    def _fail(self, run_id: str, reason: str) -> None:
        """Mark the run failed with a readable reason (the API shows it as is)."""
        log.warning("run failed: %s", reason[:200], extra={"run_id": run_id})
        self._close_run(run_id, "failed", deterministic=False, error=reason[:500])

    def _close_run(
        self, run_id: str, status: str, deterministic: bool, error: str | None = None
    ) -> None:
        """Store how a run ended, trying once more if the database fails."""

        def save() -> None:
            """One attempt."""
            self.deps.repo.finish_run(
                run_id,
                status,
                self.deps.settings.llm_model_fallback,
                deterministic=deterministic,
                error=error,
            )

        try:
            save()
        except psycopg.Error as exc:
            log.warning(
                "closing the run failed (%s); trying once more",
                type(exc).__name__,
                extra={"run_id": run_id},
            )
            save()

    def get_run(self, run_id: str) -> dict:
        """The stored run, with what its references mean; a paused run also says why it waits."""
        run = self.deps.repo.get_run(run_id)
        if run is None:
            raise NotFound(f"run {run_id} not found")
        if run["status"] == "running" and self._abandoned(run_id, run["started_at"]):
            self.deps.repo.fail_orphan(run_id, self._orphan_age_s())
            run = self.deps.repo.get_run(run_id) or run
        run["review_reasons"] = []
        run["review_threshold"] = self.deps.settings.review_confidence
        # What each cited ID means, once the run has stopped (it is polled while running).
        run["references"] = (
            {} if run["status"] == "running" else describe(run, self.deps.repo.log_lines)
        )
        if run["status"] == "awaiting_review":
            snapshot = self.graph.get_state(run_config(run_id))
            for pending in snapshot.interrupts:
                run["review_reasons"] += pending.value.get("reasons", [])
        return run

    def run_incident(self, run_id: str) -> str:
        """The incident a run belongs to, without loading the run; NotFound for an unknown run."""
        incident_id = self.deps.repo.run_incident(run_id)
        if incident_id is None:
            raise NotFound(f"run {run_id} not found")
        return incident_id

    def latest_run(self, incident_id: str) -> dict | None:
        """The incident's latest run as `get_run` returns it, or None if it was never analysed.

        Only runs of this service's run mode count, as on the dashboard. Raises NotFound for an
        unknown incident.
        """
        self.get_incident(incident_id)
        run_id = self.deps.repo.latest_run_id(incident_id, self.default_run_mode)
        return self.get_run(run_id) if run_id else None

    def _orphan_age_s(self) -> int:
        """Age after which a 'running' run cannot still be alive: the deadline plus a grace."""
        settings = self.deps.settings
        return settings.run_deadline_s + settings.run_orphan_grace_s

    def _abandoned(self, run_id: str, started_at: datetime) -> bool:
        """True if a 'running' run has no live process behind it.

        The API fails its leftover runs when it starts. One can still be cut off later, if its
        result could not be saved; reading it is when that is noticed. A run this process has
        queued or is running is alive however old it is (it may have waited for a worker); any
        other run is dead once it is past its deadline plus the grace period.
        """
        with self._live_lock:
            if run_id in self._live:
                return False
        return datetime.now(UTC) - started_at > timedelta(seconds=self._orphan_age_s())

    def review(self, run_id: str, review: HumanReview, reviews_seen: int | None = None) -> dict:
        """Resume a paused run with the review, or just record it if the run has finished.

        The comment and the step notes are masked first, so neither the review tables nor the
        checkpoint hold them raw. Raises InvalidInput if masking makes one too long or a verdict
        names a step the report does not have, NotFound for an unknown run and Conflict for a
        run that cannot be reviewed now or has had other reviews than the `reviews_seen` ones.
        """
        review = self._masked_review(review)
        # Without the lock, two clicks both read "awaiting_review" and both resume the run,
        # which stores two reviews and finalizes the run twice.
        with self._review_lock:
            run = self.get_run(run_id)
            _check_step_numbers(run, review)
            if run["status"] == "awaiting_review" and run["reviews"]:
                # An earlier click stored its review, then failed before the run was closed.
                # Close it with that review; a different decision is then recorded after it.
                self._resume(run_id, _latest_review(run))
                run = self.get_run(run_id)
            if _repeats_latest_review(run, review):
                return run  # a repeated click: this decision is already stored
            # Reviews are only ever added, so their number says if the reviewer saw them all.
            if reviews_seen is not None and reviews_seen != len(run["reviews"]):
                raise Conflict(
                    "someone else reviewed this report since you opened it; "
                    "reload the page to see their answer"
                )
            if run["status"] == "awaiting_review":
                self._resume(run_id, review)
            elif run["status"] == "completed":
                self.deps.repo.insert_review(
                    run_id,
                    review.decision,
                    review.corrected_category.value if review.corrected_category else None,
                    review.corrected_origin.value if review.corrected_origin else None,
                    review.comments,
                    review.reviewer,
                    [verdict.model_dump() for verdict in review.step_verdicts],
                )
                self._figures_changed()
            else:
                raise Conflict(f"run {run_id} is {run['status']}; it cannot be reviewed now")
        return self.get_run(run_id)

    def _resume(self, run_id: str, review: HumanReview) -> None:
        """Continue a paused run with `review`; a failing step marks the run failed."""
        try:
            self.graph.invoke(resume_with(review.model_dump(mode="json")), run_config(run_id))
        except NodeFailed as exc:
            self._fail(run_id, str(exc))
        finally:
            self._figures_changed()

    def _masked_review(self, review: HumanReview) -> HumanReview:
        """`review` with its comment and step notes masked; blank notes become None."""
        masked = review.model_dump()
        if review.comments:
            masked["comments"] = self._mask(review.comments)
        for verdict in masked["step_verdicts"]:
            note = (verdict["note"] or "").strip()
            verdict["note"] = self._mask(note) if note else None
        try:
            return HumanReview.model_validate(masked)
        except ValidationError:
            raise InvalidInput(
                "the comment or a step note is too long once personal data is masked; shorten it"
            ) from None

    def sweep_orphans(self) -> int:
        """Fail runs a previous process left running; return how many.

        For the API's start only, once it holds the database: no other process runs its mode, so
        its leftovers are dead at any age. An evaluation may be running, so its runs must be old.
        """
        failed = self.deps.repo.sweep_orphans(self.default_run_mode, self._orphan_age_s())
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
            "resets_at": reset.isoformat(),
            "resets_at_ist": reset.astimezone(IST).strftime("%Y-%m-%d %H:%M IST"),
            "checked_at": datetime.now(UTC).isoformat(),
        }

    def evidence_lines(self, run: dict) -> list[dict]:
        """Original log lines behind the report's log references, and the lines hidden from the
        model as instruction-like; each line says `quarantined` (shown as plain text in the UI).
        """
        report = run.get("report") or {}
        refs = report.get("evidence_refs", [])
        cited = [int(ref.removeprefix("log:")) for ref in refs if ref.startswith("log:")]
        quarantined = {
            log_id
            for step in run.get("steps", [])
            for log_id in ((step.get("output") or {}).get("log_findings") or {}).get(
                "quarantined_log_ids", []
            )
        }
        log_ids = list(dict.fromkeys([*cited, *quarantined]))
        lines = self.deps.repo.log_lines(log_ids) if log_ids else []
        return [{**line, "quarantined": line["log_id"] in quarantined} for line in lines]

    def shutdown(self, wait_s: float = SHUTDOWN_WAIT_S) -> None:
        """Stop taking runs and give those in progress `wait_s` to finish.

        Runs still going after that, and queued ones, are marked failed ("interrupted by
        restart"), so nobody waits for them.
        """
        self._pool.shutdown(wait=False, cancel_futures=True)
        wait_for(list(self._futures), timeout=wait_s)
        with self._live_lock:
            unfinished = list(self._live)
        for run_id in unfinished:
            try:
                self.deps.repo.fail_orphan(run_id, 0)
            except psycopg.Error as exc:  # closed the next time it is read
                log.warning(
                    "the run could not be closed (%s)", type(exc).__name__, extra={"run_id": run_id}
                )


def _check_step_numbers(run: dict, review: HumanReview) -> None:
    """Raise InvalidInput if a verdict names a fix step the run's report does not have."""
    steps = {step["order"] for step in (run.get("report") or {}).get("recommended_fix", [])}
    unknown = [verdict.order for verdict in review.step_verdicts if verdict.order not in steps]
    if unknown:
        raise InvalidInput(f"this report has no fix step {unknown[0]}")


def _latest_review(run: dict) -> HumanReview:
    """The run's latest stored review."""
    stored = run["reviews"][-1]
    return HumanReview.model_validate({name: stored[name] for name in HumanReview.model_fields})


def _repeats_latest_review(run: dict, review: HumanReview) -> bool:
    """True if the run's latest stored review is exactly this decision (a repeated click)."""
    stored = run.get("reviews") or []
    wanted = review.model_dump(mode="json")
    return bool(stored) and all(stored[-1].get(key) == value for key, value in wanted.items())
