"""Regression check: run the fixed cases, compare with the accepted baseline, pass or fail.

    uv run python -m rca.eval.regression                    # offline: no model, no key, free
    uv run python -m rca.eval.regression --mode live        # with the model; about 90 requests
    uv run python -m rca.eval.regression --cases known-dns-forwarder,provider-timeout
    uv run python -m rca.eval.regression --accept           # make this run the new baseline

Run `live` after every prompt or model change: offline runs no prompt, so it only notices changes
in search, correlation, the evidence-only report, provider switching and the code checks.

The cases are in regression_cases.toml, the limits in config/regression.toml and the accepted
runs in config/regression_baseline_<mode>.json. Everything runs in a database of its own,
rca_regression, on the configured server; it is built on first use and again when the generated
data changes. Reports go to reports/regression_<time>_<mode>.md and .json.

Exit code: 0 passed, 1 failed, 2 incomplete (some cases left out, or the daily quota ran low).
"""

import argparse
import hashlib
import json
import math
import os
import sys
import tempfile
import time
import tomllib
from collections import defaultdict
from collections.abc import Iterable
from contextlib import nullcontext
from dataclasses import dataclass, field, replace
from datetime import UTC, datetime
from importlib import resources
from pathlib import Path
from typing import Any, Literal

import psycopg
from psycopg import sql
from pydantic import BaseModel, ConfigDict, Field

import rca
from rca.agents.prompts import load_prompt
from rca.config import Settings, get_settings
from rca.data_gen.cli import generate
from rca.data_gen.seed import load
from rca.db.migrate import apply_migrations
from rca.db.pool import connect
from rca.db.repositories import Repository
from rca.errors import (
    LLMModelNotFound,
    LLMRateLimited,
    LLMRequestRejected,
    LLMServerError,
    LLMTimeout,
    RCAError,
)
from rca.eval import planted, run_eval
from rca.eval.judge import judge_run
from rca.eval.metrics import mean, percentile
from rca.eval.regression_report import CASES, METRICS, Check, newly_failed, write_report
from rca.eval.scoring import IncidentResult, _model, score_run
from rca.llm.gateway import GeminiGateway
from rca.llm.gemini_client import RawResponse
from rca.orchestration.graph import make_checkpointer
from rca.schemas.api import IncidentCreate, PastedText
from rca.schemas.findings import CorrelationReport, LogFindings
from rca.schemas.knowledge import ChangeReport, KnowledgeResult
from rca.schemas.llm import GroundingLLM
from rca.schemas.report import RootCauseReport
from rca.services.deps import Deps, build_deps, llm_configured
from rca.services.rca_service import RCAService

DATABASE = "rca_regression"
REPORTS_DIR = Path("reports")
LIMITS_FILE = Path("config/regression.toml")
DB_INIT = Path("db/init")
FIRST_TICKET = 900_001  # the generated incidents have four-digit numbers
UNKNOWN = "UNKNOWN"
NO_LIMIT = 10**9
ROLES = ("default", "fallback", "backup")
PASSED, FAILED, INCOMPLETE = 0, 1, 2

Mode = Literal["offline", "live"]


# --------------------------------------------------------------------------- the files
class _Strict(BaseModel):
    """A part of a hand-written file: a misspelt key is an error, not ignored."""

    model_config = ConfigDict(extra="forbid")


Reply = Literal["ok", "cut_off", "timeout", "rate_limit", "server_error", "refused", "model_gone"]


class CaseInput(_Strict):
    """What a case feeds in; which fields it needs depends on its kind."""

    scenario: str = ""
    difficulty: str = ""
    title: str = ""
    symptom: str = ""
    severity: str = ""
    reported_at: str = ""
    affected_services: list[str] = []
    paste_service: str = ""
    logs: str = ""
    replies: dict[Literal["default", "fallback", "backup"], list[Reply]] = {}
    plant: str = ""


class Expected(_Strict):
    """The answer a case must get. `review` is only checked when it is true."""

    category: str = ""
    acceptable: list[str] = []
    origin: str | None = None
    fix_actions: list[str] = []
    docs: list[str] = []
    review: bool = False
    absent: list[str] = []  # text that must be masked everywhere
    answered_by: str = ""
    reasons: list[str] = []
    repaired: bool = False
    flagged: bool = False


class Case(_Strict):
    """One regression case."""

    id: str
    kind: Literal["incident", "ticket", "provider", "fact_check"]
    why: str
    covers: list[str] = Field(min_length=1)
    model: bool = False  # says nothing without a model
    input: CaseInput
    expect: Expected


class Limit(_Strict):
    """What one metric may be, and how much worse than the baseline it may get."""

    min: float | None = None
    max: float | None = None
    max_drop: float | None = None
    max_rise: float | None = None


class Limits(_Strict):
    """The limits of one mode."""

    max_newly_failed: int = Field(ge=0)
    metrics: dict[str, Limit]


def load_cases() -> list[Case]:
    """The regression cases, checked for misspelt keys and repeated IDs."""
    text = resources.files("rca.eval").joinpath("regression_cases.toml").read_text("utf-8")
    cases = [Case.model_validate(case) for case in tomllib.loads(text)["case"]]
    if len({case.id for case in cases}) != len(cases):
        raise ValueError("regression_cases.toml: two cases have the same id")
    return cases


def load_limits(path: Path, mode: Mode) -> Limits:
    """The limits of `mode`; raises for a metric this module does not measure."""
    limits = Limits.model_validate(tomllib.loads(path.read_text("utf-8"))[mode])
    if unknown := set(limits.metrics) - set(METRICS):
        raise ValueError(f"{path}: no such metric: {', '.join(sorted(unknown))}")
    return limits


# --------------------------------------------------------------------------- results
@dataclass
class CaseResult:
    """How one case went. `passed` is None if it could not be checked."""

    id: str
    kind: str
    passed: bool | None
    problems: list[str] = field(default_factory=list)
    measures: dict[str, float] = field(default_factory=dict)


def aggregate(results: Iterable[CaseResult]) -> dict[str, float]:
    """Every metric that at least one case measured."""
    values: dict[str, list[float]] = defaultdict(list)
    for result in results:
        for name, value in result.measures.items():
            values[name].append(value)
    latencies = values.pop("latency_s", [])
    metrics = {name: mean(found) for name, found in values.items()}
    if latencies:
        metrics["latency_p50_s"] = percentile(latencies, 0.5)
        metrics["latency_p95_s"] = percentile(latencies, 0.95)
    return {name: metrics[name] for name in METRICS if name in metrics}


def score(case: Case, run: dict[str, Any], result: IncidentResult, mode: Mode) -> CaseResult:
    """Check one finished analysis against what the case expects."""
    want = case.expect
    report = run.get("report") or {}
    sentences = 1 + len(report.get("reasoning_steps", []))
    flagged = result.unsupported_claims or 0
    guessed = want.category == UNKNOWN and result.predicted_category != UNKNOWN
    right = result.predicted_category in (want.category, *want.acceptable)
    leaked = [text for text in want.absent if text in json.dumps(run, default=str)]
    checks = {
        f"the analysis failed: {result.error}": not result.succeeded,
        f"cause {result.predicted_category}, expected {want.category}": not right,
        f"origin {result.predicted_origin}, expected {want.origin}": not result.origin_correct,
        "was not sent to a person": want.review and not result.needs_review,
        "cites something it was not shown": result.citation_validity < 1,
        f"{flagged} unsupported claims": flagged > 0,
        f"{len(leaked)} private values not masked": bool(leaked),
    }
    measures = {
        "accuracy": float(right),
        "origin_accuracy": float(result.origin_correct),
        "recall_at_5": result.recall_at_5,
        "mrr": result.reciprocal_rank,
        "faithfulness": result.citation_validity * max(0.0, 1 - flagged / sentences),
        "hallucination_rate": float(guessed or flagged > 0 or result.citation_validity < 1),
        "run_success": float(result.succeeded),
        "latency_s": (result.latency_ms - result.wait_ms) / 1000,
    }
    if want.category != UNKNOWN:
        measures["completeness"] = completeness(report)
        measures["fix_coverage"] = result.fix_coverage
    if want.review:
        measures["review_safety"] = float(result.needs_review)
    if want.absent:
        measures["leak_rate"] = float(bool(leaked))
    if mode == "live":
        measures |= {
            "llm_calls": float(result.llm_calls),
            "tokens": float(result.tokens),
            "cost_usd": result.cost_usd,
        }
        # A window without log lines gets the fixed report, whatever the model could do.
        if case.kind == "incident":
            measures["model_answered"] = float(not result.deterministic)
    problems = [problem for problem, wrong in checks.items() if wrong]
    measured = {name: value for name, value in measures.items() if not math.isnan(value)}
    return CaseResult(case.id, case.kind, not problems, problems, measured)


def completeness(report: dict[str, Any]) -> float:
    """Share of the parts an engineer needs that the report has."""
    steps = report.get("recommended_fix") or []
    parts = (
        report.get("summary"),
        report.get("evidence_refs"),
        report.get("escalate_to"),
        report.get("verification_steps"),
        steps,
        steps
        and all(step.get("where") and step.get("how") and step.get("check") for step in steps),
    )
    return sum(map(bool, parts)) / len(parts)


# --------------------------------------------------------------------------- the gate
def absolute_checks(metrics: dict[str, float], limits: Limits) -> list[Check]:
    """The fixed limits; a metric nothing measured fails, or a broken case would go unnoticed."""
    checks = []
    for name, limit in limits.metrics.items():
        value = metrics.get(name, math.nan)
        if limit.min is not None:
            checks.append(Check(name, f"at least {limit.min:g}", value >= limit.min - 1e-9))
        if limit.max is not None:
            checks.append(Check(name, f"at most {limit.max:g}", value <= limit.max + 1e-9))
    return checks


def baseline_checks(
    record: dict[str, Any], baseline: dict[str, Any], limits: Limits
) -> list[Check]:
    """How much worse than the baseline each metric, and the list of failed cases, may get."""
    checks = []
    for name, limit in limits.metrics.items():
        before = baseline["metrics"].get(name)
        if before is None:  # not measured then, so there is nothing to compare
            continue
        change = record["metrics"].get(name, math.nan) - before
        if limit.max_drop is not None:
            text = f"at most {limit.max_drop:g} below the baseline"
            checks.append(Check(name, text, change >= -limit.max_drop - 1e-9))
        if limit.max_rise is not None:
            text = f"at most {limit.max_rise:g} above the baseline"
            checks.append(Check(name, text, change <= limit.max_rise + 1e-9))
    broken = newly_failed(record, baseline)
    text = f"at most {limits.max_newly_failed} that passed before"
    checks.append(Check(CASES, text, len(broken) <= limits.max_newly_failed))
    return checks


# --------------------------------------------------------------------------- failing providers
class Script:
    """Model providers that answer as written in a case, on a clock that skips the waiting."""

    def __init__(self, replies: dict[str, list[str]], timeout_s: int) -> None:
        """`replies` by model name; a timeout takes `timeout_s`, any other reply a second."""
        self._replies = replies
        self._timeout_s = timeout_s
        self._sent: dict[str, int] = defaultdict(int)
        self.skipped_s = 0.0

    def generate(self, *, model: str, **_: Any) -> RawResponse:
        """The next reply of `model`; its last one repeats."""
        replies = self._replies[model]
        reply = replies[min(self._sent[model], len(replies) - 1)]
        self._sent[model] += 1
        self.skipped_s += self._timeout_s if reply == "timeout" else 1
        errors = {
            "timeout": LLMTimeout("scripted"),
            "rate_limit": LLMRateLimited("scripted"),
            "server_error": LLMServerError("scripted"),
            "refused": LLMRequestRejected("scripted"),
            "model_gone": LLMModelNotFound("scripted"),
        }
        if reply in errors:
            raise errors[reply]
        answer = GroundingLLM(unsupported_claims=[], verdict="supported").model_dump_json()
        return RawResponse(text=answer if reply == "ok" else answer[:-20], tokens_in=100)

    def sleep(self, seconds: float) -> None:
        """Count the seconds instead of waiting."""
        self.skipped_s += seconds

    def clock(self) -> float:
        """Now, plus the time skipped so far."""
        return time.time() + self.skipped_s


class _Provider:
    """One provider of a script. The gateway tells providers apart by object, as in the app."""

    def __init__(self, script: Script) -> None:
        """Answer from `script`."""
        self.generate = script.generate


def scripted_gateway(case: Case, deps: Deps) -> tuple[GeminiGateway, Script]:
    """The app's own gateway over the case's scripted providers."""
    names = {role: f"scripted-{role}" for role in ROLES}  # never counted as real requests
    script = Script(
        {names[role]: list(replies) for role, replies in case.input.replies.items()},
        deps.settings.llm_timeout_s,
    )
    settings = deps.settings.model_copy(
        update={
            **{f"llm_model_{role}": name for role, name in names.items()},
            "llm_cache_enabled": False,
            **{name: NO_LIMIT for name in ("llm_rpm", "llm_rpd", "llm_backup_rpm")},
            "llm_backup_rpd": NO_LIMIT,
        }
    )
    gateway = GeminiGateway(
        _Provider(script),
        settings,
        deps.repo,
        settings.require("pseudonym_secret").encode(),
        sleep=script.sleep,
        clock=script.clock,
        pause_clock=script.clock,
        backup_client=_Provider(script),
    )
    return gateway, script


def check_provider(case: Case, deps: Deps) -> CaseResult:
    """Send one fact-check prompt through failing providers: who answers, why, and how fast."""
    gateway, script = scripted_gateway(case, deps)
    prompt = load_prompt("verifier")
    limit_s = deps.settings.run_deadline_s
    problems = []
    try:
        result = gateway.generate_structured(
            task="regression.provider",
            system=prompt.system,
            user_parts=["Task: list the report's unsupported claims, and give a verdict."],
            schema=GroundingLLM,
            deadline=script.clock() + limit_s,
            prompt_version=prompt.version,
        )
    except RCAError as exc:
        problems.append(f"no model answered: {type(exc).__name__}")
    else:
        answered_by = result.model.removeprefix("scripted-")
        reasons = [switch.reason for switch in result.switches]
        if answered_by != case.expect.answered_by:
            problems.append(f"{answered_by} answered, expected {case.expect.answered_by}")
        if reasons != case.expect.reasons:
            problems.append(f"switch reasons {reasons}, expected {case.expect.reasons}")
        if result.repaired != case.expect.repaired:
            problems.append(f"repaired is {result.repaired}, expected {case.expect.repaired}")
    if script.skipped_s > limit_s:
        problems.append(f"took {script.skipped_s:.0f} s, over the {limit_s} s limit")
    return _provider_result(case, problems)


def _provider_result(case: Case, problems: list[str]) -> CaseResult:
    """A provider case's result: it counts towards fallback reliability only."""
    measures = {"fallback_reliability": float(not problems)}
    return CaseResult(case.id, case.kind, not problems, problems, measures)


# --------------------------------------------------------------------------- running
class Runner:
    """Runs the cases one after another through the service the API uses."""

    def __init__(self, deps: Deps, saver: Any, mode: Mode) -> None:
        """Keep the finished analyses, so a planted-error case can reuse one."""
        self.deps, self.saver, self.mode = deps, saver, mode
        self.service = RCAService(deps, saver, workers=1, default_run_mode="eval")
        self.runs: dict[str, tuple[dict[str, Any], dict[str, Any]]] = {}  # case ID: run, label
        self._by_incident: dict[str, dict[str, Any]] = {}

    def run(self, case: Case) -> CaseResult:
        """Run and score one case."""
        if case.model and self.mode == "offline":
            return CaseResult(case.id, case.kind, None, ["needs the model (--mode live)"])
        if case.kind == "fact_check":
            return self._fact_check(case)
        if case.kind == "provider":
            return self._outage(case) if case.input.scenario else check_provider(case, self.deps)
        incident_id = self._ticket(case) if case.kind == "ticket" else self._incident(case)
        run = self._analyse(self.service, incident_id)
        self.runs[case.id] = (run, self._label(case, incident_id))
        return self._scored(case, run)

    def _label(self, case: Case, incident_id: str) -> dict[str, Any]:
        """The expected answer in the shape rca-eval's scoring reads."""
        return {
            "incident_id": incident_id,
            "difficulty": case.input.difficulty or case.kind,
            "root_cause_category": case.expect.category,
            "acceptable_categories": case.expect.acceptable,
            "origin_service": case.expect.origin,
            "key_fix_actions": case.expect.fix_actions,
            "relevant_doc_ids": case.expect.docs,
        }

    def _scored(self, case: Case, run: dict[str, Any]) -> CaseResult:
        """Score a run, with its cost and, in live mode, a look at what was sent to the model."""
        result = score_run(run, self._label(case, run["incident_id"]))
        run_eval._add_costs(self.deps.settings, [result])
        sent = getattr(self.deps.gateway, "payload_log", [])
        return score(case, {**run, "sent_to_model": sent}, result, self.mode)

    def _analyse(self, service: RCAService, incident_id: str) -> dict[str, Any]:
        """One analysis; a run that waits for a person is approved once it has been read."""
        run_id = service.start_run(incident_id, wait=True)
        run = service.get_run(run_id)
        if run["status"] == "awaiting_review":
            service.review(run_id, run_eval._auto_approval())
        self._by_incident[incident_id] = run
        return run

    def _incident(self, case: Case) -> str:
        """The first generated incident of the case's scenario and difficulty."""
        with connect(self.deps.settings, "eval") as conn:
            row = conn.execute(
                "SELECT incident_id FROM eval.ground_truth JOIN app.incidents USING (incident_id) "
                "WHERE scenario_type = %s AND difficulty = %s ORDER BY reported_at LIMIT 1",
                (case.input.scenario, case.input.difficulty),
            ).fetchone()
        if row is None:
            raise SystemExit(f"{case.id}: the dataset has no such incident")
        return row[0]

    def _ticket(self, case: Case) -> str:
        """The case's own ticket, created with its pasted log on first use."""
        tickets = [other.id for other in load_cases() if other.kind == "ticket"]
        incident_id = f"INC-{FIRST_TICKET + tickets.index(case.id)}"
        given = case.input
        if self.deps.repo.get_incident(incident_id) is None:
            body = IncidentCreate(
                incident_id=incident_id,
                title=given.title,
                symptom=given.symptom.strip(),
                severity=given.severity,
                reported_at=given.reported_at,
                affected_services=given.affected_services,
            )
            self.service.create_incident(body.model_dump())
        if given.logs and not self.deps.repo.pasted_logs(incident_id):
            paste = PastedText(
                text=given.logs.strip(), service=given.paste_service, timezone="UTC", save=True
            )
            self.service.add_logs(incident_id, paste, run_eval.REVIEWER)
        return incident_id

    def _outage(self, case: Case) -> CaseResult:
        """A whole analysis while every provider fails: the evidence-only report must be right."""
        gateway, _ = scripted_gateway(case, self.deps)
        service = RCAService(
            replace(self.deps, gateway=gateway), self.saver, workers=1, default_run_mode="eval"
        )
        try:
            run_id = service.start_run(self._incident(case), wait=True)
            run = service.get_run(run_id)
        finally:
            service.shutdown()
        scored = self._scored(case, run)
        problems = list(scored.problems)
        if not (run.get("report") or {}).get("deterministic"):
            problems.append("the report does not say it was written without the model")
        return _provider_result(case, problems)

    def _fact_check(self, case: Case) -> CaseResult:
        """Plant one error in a report and see whether the app's fact check notices it."""
        incident_id = self._incident(case)
        run = self._by_incident.get(incident_id) or self._analyse(self.service, incident_id)
        evidence = planted.Evidence(
            incident_id,
            self.deps.repo.get_incident(incident_id)["title"],
            _model(run, "report", RootCauseReport),
            _model(run, "log_findings", LogFindings),
            _model(run, "correlation", CorrelationReport),
            _model(run, "knowledge", KnowledgeResult),
            _model(run, "change", ChangeReport),
        )
        if not (
            evidence.report and evidence.findings and evidence.correlation and evidence.knowledge
        ):
            return CaseResult(case.id, case.kind, False, ["the analysis has no report to damage"])
        damaged = next(
            damage for damage in planted.plant(evidence) if damage.name == case.input.plant
        )
        outcome = planted.check(
            evidence, damaged, lambda allowed: planted._context(self.deps, allowed)
        )
        if outcome.flagged is None:
            return CaseResult(case.id, case.kind, None, [f"not checked: {outcome.detail}"])
        passed = outcome.flagged == case.expect.flagged
        problems = [] if passed else ["the fact check did not notice it"]
        measures = {"planted_caught": float(outcome.flagged)}
        return CaseResult(case.id, case.kind, passed, problems, measures)

    def judge(self, results: list[CaseResult], count: int) -> None:
        """Add the LLM judge's two scores to an evenly spread sample of the analyses."""
        judged = [result for result in results if result.id in self.runs]
        for result in judged[:: max(1, len(judged) // count)][:count]:
            if run_eval._requests_left(self.service) < 2:  # one call, plus a possible repair
                return
            if given := judge_run(self.deps.gateway, *self.runs[result.id]):
                result.measures["judge_correctness"] = float(given.correctness)
                result.measures["judge_groundedness"] = float(given.groundedness)


def run_cases(runner: Runner, cases: list[Case], judge: int) -> tuple[list[CaseResult], str]:
    """Run the cases in order; the second value says why it stopped early, if it did."""
    settings, results, stopped = runner.deps.settings, [], ""
    for number, case in enumerate(cases, start=1):
        if (
            runner.mode == "live"
            and run_eval._requests_left(runner.service) < settings.llm_max_calls_per_run
        ):
            stopped = f"daily model quota nearly used up after {number - 1} cases"
            break
        result = runner.run(case)
        results.append(result)
        word = {True: "ok", False: "FAIL", None: "skipped"}[result.passed]
        print(f"  {number:2}/{len(cases)} {case.id:34} {word:8}{'; '.join(result.problems)}")
        sys.stdout.flush()
    if judge and runner.mode == "live":
        runner.judge(results, judge)
    return results, stopped


# --------------------------------------------------------------------------- the database
def _digest(*parts: bytes) -> str:
    """A short fingerprint."""
    return hashlib.sha256(b"\0".join(parts)).hexdigest()[:12]


def _text(path: Any) -> bytes:
    """A file's text without the line-ending differences between computers."""
    return path.read_text(encoding="utf-8").encode()


def data_fingerprint(cases: list[Case]) -> str:
    """Changes when the generated data, its loading or a written ticket changes."""
    source = Path(rca.__file__).parent
    files = [
        *sorted((source / "data_gen").glob("*.py")),
        *sorted((source / "db" / "migrations").glob("*.sql")),
        *sorted((source / "privacy").glob("*.py")),
        *(source / "rag" / name for name in ("chunking.py", "ingest.py", "embedder.py")),
        source / "taxonomy.py",
        *sorted(DB_INIT.glob("*.sql")),
    ]
    tickets = [case.input.model_dump_json().encode() for case in cases if case.kind == "ticket"]
    return _digest(*map(_text, files), *tickets)


def prepare_database(settings: Settings, wanted: str) -> None:
    """Make sure rca_regression holds the data `wanted` names; build it if not (about 30 s).

    The fingerprint is written last, as the database's comment, so a build that was interrupted
    is done again. Only this database is ever dropped.
    """
    if settings.postgres_db != DATABASE:
        raise ValueError(f"refusing to rebuild {settings.postgres_db}")
    name = sql.Identifier(DATABASE)
    owner = settings.model_copy(update={"postgres_db": "postgres"}).dsn("owner")
    with psycopg.connect(owner, autocommit=True, connect_timeout=5) as server:
        row = server.execute(
            "SELECT shobj_description(oid, 'pg_database') FROM pg_database WHERE datname = %s",
            (DATABASE,),
        ).fetchone()
        if row and row[0] == wanted:
            return
        print(f"building the database {DATABASE}", flush=True)
        server.execute(sql.SQL("DROP DATABASE IF EXISTS {}").format(name))
        server.execute(sql.SQL("CREATE DATABASE {}").format(name))
        with psycopg.connect(settings.dsn("owner"), autocommit=True) as conn:
            for script in sorted(DB_INIT.glob("*.sql")):
                conn.execute(script.read_text(encoding="utf-8"))
            apply_migrations(conn)
        with tempfile.TemporaryDirectory() as folder:
            generate(42, "medium", Path(folder))
            load(Path(folder))
        server.execute(sql.SQL("COMMENT ON DATABASE {} IS {}").format(name, sql.Literal(wanted)))


def regression_settings(mode: Mode) -> Settings:
    """The app's settings, on the regression database, without what would blur the scores.

    As in rca-eval: no learned documents, no pause after failures and no backup provider, and
    the answer cache off so that every answer and its time are new. Requests already sent today
    from the configured database count against the daily quota here too.
    """
    main = get_settings()
    updates: dict[str, Any] = {
        "rag_include_learned": False,
        "llm_pause_after_failures": 0,
        "llm_model_backup": "",
        "llm_cache_enabled": False,
        "llm_log_payloads": True,  # kept in memory, to check that private data was masked
    }
    if mode == "live" and main.postgres_db != DATABASE:
        with connect(main, "app", autocommit=True) as conn:
            requests_today = Repository(lambda: nullcontext(conn)).requests_today
            used = max(map(requests_today, (main.llm_model_default, main.llm_model_fallback)))
        updates["llm_rpd"] = max(1, main.llm_rpd - used)
    os.environ["POSTGRES_DB"] = DATABASE  # rca.data_gen.seed reads the settings itself
    get_settings.cache_clear()
    return get_settings().model_copy(update=updates)


# --------------------------------------------------------------------------- the command
def configuration(settings: Settings, mode: Mode, cases: list[Case]) -> dict[str, str]:
    """What a change in the numbers can come from: models, prompts, settings, data and code."""
    folder = resources.files("rca.llm.prompts")
    names = sorted(entry.name for entry in folder.iterdir() if entry.name.endswith(".md"))
    prompts = {
        f"prompt {name.removesuffix('.md')}": (
            f"{load_prompt(name.removesuffix('.md')).version} "
            f"({_digest(_text(folder.joinpath(name)))})"
        )
        for name in names
    }
    models = {"model": settings.llm_model_default, "fallback model": settings.llm_model_fallback}
    return {
        "commit": run_eval._commit(),
        **(models if mode == "live" else {"model": "none"}),
        **prompts,
        **{key: str(value) for key, value in run_eval._settings_snapshot(settings).items()},
        "data": data_fingerprint(cases),
        "cases": _digest(*(case.model_dump_json().encode() for case in cases)),
    }


def _chosen(cases: list[Case], wanted: str) -> list[Case]:
    """The named cases, or all of them; exits on a name that does not exist."""
    names = {name.strip() for name in wanted.split(",") if name.strip()}
    if missing := names - {case.id for case in cases}:
        raise SystemExit(f"no such case: {', '.join(sorted(missing))}")
    return [case for case in cases if not names or case.id in names]


def verdict(
    record: dict[str, Any], baseline: dict[str, Any] | None, limits: Limits
) -> tuple[int, list[Check]]:
    """The exit code and every check behind it. An incomplete run is never called a pass."""
    checks = absolute_checks(record["metrics"], limits)
    if baseline:
        checks += baseline_checks(record, baseline, limits)
    if record["incomplete"]:
        return INCOMPLETE, checks
    return (PASSED if all(check.ok for check in checks) else FAILED), checks


def _baseline(path: Path, mode: Mode, configured: dict[str, str]) -> tuple[dict | None, str]:
    """The baseline to compare with, or None and the reason there is no comparison."""
    if not path.exists():
        return None, f"no baseline yet ({path}); make one with --accept"
    baseline = json.loads(path.read_text(encoding="utf-8"))
    if baseline["mode"] != mode:
        raise SystemExit(f"{path} is a {baseline['mode']} run, this one is {mode}")
    if baseline["configuration"]["cases"] != configured["cases"]:
        return None, "the cases changed since the baseline, so the numbers do not compare"
    return baseline, ""


def main(argv: list[str] | None = None) -> int:
    """Entry point: run the cases, write the report and return the exit code."""
    parser = argparse.ArgumentParser(prog="rca.eval.regression", description="regression check")
    parser.add_argument("--mode", choices=("offline", "live"), default="offline")
    parser.add_argument("--cases", default="", metavar="IDS", help="only these, comma-separated")
    parser.add_argument("--limits", type=Path, default=LIMITS_FILE, help="the limits file")
    parser.add_argument("--baseline", type=Path, help="an earlier .json report to compare with")
    parser.add_argument("--judge", type=int, default=0, metavar="N", help="LLM-judge N analyses")
    parser.add_argument("--accept", action="store_true", help="make this run the new baseline")
    args = parser.parse_args(argv)
    limits = load_limits(args.limits, args.mode)
    all_cases = load_cases()
    cases = _chosen(all_cases, args.cases)
    accepted = args.limits.with_name(f"regression_baseline_{args.mode}.json")
    if args.baseline and not args.baseline.exists():
        parser.error(f"{args.baseline} does not exist")

    settings = regression_settings(args.mode)
    if args.mode == "live" and not llm_configured(settings):
        raise SystemExit("the model is off (LLM_ENABLED or GEMINI_API_KEY); use --mode offline")
    configured = configuration(settings, args.mode, all_cases)
    baseline, no_comparison = _baseline(args.baseline or accepted, args.mode, configured)
    prepare_database(settings, configured["data"])

    started = datetime.now(UTC)
    with build_deps(settings, use_llm=args.mode == "live") as deps:
        pool, saver = make_checkpointer(settings)
        runner = Runner(deps, saver, args.mode)
        try:
            results, stopped = run_cases(runner, cases, args.judge)
        finally:
            runner.service.shutdown()
            pool.close()
    if len(cases) < len(all_cases):
        stopped = stopped or f"only {len(cases)} of {len(all_cases)} cases were chosen"
    record = {
        "id": f"regression_{started:%Y%m%dT%H%M%SZ}_{args.mode}",
        "mode": args.mode,
        "started_at": f"{started:%Y-%m-%d %H:%M} UTC",
        "incomplete": stopped,
        "configuration": configured,
        "metrics": aggregate(results),
        "cases": [vars(result) for result in results],
    }
    why = {case.id: case.why for case in cases}
    code, checks = verdict(record, baseline, limits)
    path = write_report(record, baseline, no_comparison, checks, code, why, REPORTS_DIR)
    print(f"{('PASSED', 'FAILED', 'INCOMPLETE')[code]}: {path}")
    if args.accept:
        if stopped or not all(c.ok for c in absolute_checks(record["metrics"], limits)):
            print("not accepted: the run is incomplete or outside the fixed limits")
            return code or FAILED
        accepted.write_text(json.dumps(record, indent=2) + "\n", encoding="utf-8", newline="\n")
        print(f"baseline: {accepted}")
    return code


if __name__ == "__main__":
    raise SystemExit(main())
