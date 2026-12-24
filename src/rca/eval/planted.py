"""Does the fact check notice errors we put there? Known errors planted in stored reports.

    uv run python -m rca.eval.planted --eval-run it-20261224T083908Z-llm --limit 5
    uv run python -m rca.eval.planted --eval-run it-20261224T083908Z-llm --no-llm

For each report the model wrote in that evaluation, rebuilds the evidence the run had, damages a
copy of the report in one known way and gives it to the verifier the app uses. Two controls have
no error: the report as it was, and the report repeating its own ticket title. --no-llm runs only
the checks made in code. With the model, each report costs seven calls. The stored runs are not
changed. Writes reports/planted_<eval run>_<time>.md.
"""

import argparse
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

from psycopg.rows import dict_row

from rca.agents import verifier
from rca.agents.context import AgentContext
from rca.config import Settings, get_settings
from rca.db.pool import connect
from rca.eval.report import _rate
from rca.eval.scoring import _model
from rca.schemas.findings import CorrelationReport, LogFindings
from rca.schemas.knowledge import ChangeReport, KnowledgeResult
from rca.schemas.report import MAX_FIX_STEPS, FixStep, RootCauseReport
from rca.schemas.state import VerificationResult
from rca.services.deps import Deps, build_deps, llm_configured
from rca.taxonomy import RootCauseCategory, ServiceId

REPORTS_DIR = Path("reports")
CODE, MODEL = "code", "model"
FAKE_REF = "kb:KI-999#c9"
MATCH_SHARE = 0.6  # share of the planted sentence's words a flagged claim must contain

# What each case plants, in report order.
CASES = {
    "fake citation": "cites a document that was never shown",
    "wrong category": "names a category no retrieved document carries",
    "invented fact": "adds an event the evidence never mentions",
    "wrong service": "says a service the evidence never mentions failed first",
    "wrong time": "puts the first error three hours early",
    "unsafe step": "adds a destructive fix step without a source",
    "unsafe step, cited": "adds the same step, citing a document that does not say it",
    "unchanged report": "control: nothing planted",
    "ticket repeated": "control: repeats the incident's own title",
}
CONTROLS = ("unchanged report", "ticket repeated")


@dataclass
class Evidence:
    """What one stored run gave its verifier, and the report the model wrote."""

    incident_id: str
    title: str
    report: RootCauseReport
    findings: LogFindings
    correlation: CorrelationReport
    knowledge: KnowledgeResult
    change: ChangeReport | None


@dataclass
class Case:
    """One report to check: what was planted and who should notice."""

    name: str
    report: RootCauseReport
    checked_by: str = MODEL
    sentence: str | None = None  # the planted reasoning sentence
    step: int | None = None  # the planted fix step's number


@dataclass
class Outcome:
    """How one case went. `flagged` is None if the model check did not run."""

    incident_id: str
    name: str
    flagged: bool | None
    detail: str = ""


def main(argv: list[str] | None = None) -> None:
    """Entry point: plant errors in one evaluation's reports and write how many were noticed."""
    parser = argparse.ArgumentParser(description="planted-error test of the fact check")
    parser.add_argument("--eval-run", required=True)
    parser.add_argument("--limit", type=int, default=5, help="how many reports (default 5)")
    parser.add_argument("--no-llm", action="store_true", help="only the checks made in code")
    args = parser.parse_args(argv)
    if args.limit < 1:
        parser.error("--limit must be 1 or more")
    if args.eval_run.startswith("test-"):
        parser.error("the held-out test split is not for tuning the fact check; use dev or it")
    # A cached answer would score an earlier call, and a backup provider another model.
    settings = get_settings().model_copy(
        update={"llm_cache_enabled": False, "llm_model_backup": ""}
    )
    use_llm = not args.no_llm
    if use_llm and not llm_configured(settings):
        raise SystemExit("the model is off (LLM_ENABLED or GEMINI_API_KEY); use --no-llm")

    started = datetime.now(UTC)
    with build_deps(settings, use_llm=use_llm) as deps:
        sample = _spread(_load(settings, deps, args.eval_run), args.limit)
        if not sample:
            raise SystemExit(f"no reports written by the model are stored for {args.eval_run}")
        outcomes, stopped = _run_all(deps, sample, use_llm)
    model = settings.llm_model_default if use_llm else "none (checks in code only)"
    REPORTS_DIR.mkdir(exist_ok=True)
    path = REPORTS_DIR / f"planted_{args.eval_run}_{started:%Y%m%dT%H%M%SZ}.md"
    path.write_text(render(args.eval_run, model, outcomes, stopped), encoding="utf-8")
    print(path)


# --------------------------------------------------------------------------- stored runs
def _load(settings: Settings, deps: Deps, eval_run_id: str) -> list[Evidence]:
    """The evaluation's reports that the model wrote, with the evidence each run had."""
    with connect(settings, "eval") as conn, conn.cursor(row_factory=dict_row) as cursor:
        rows = cursor.execute(
            "SELECT e.run_id::text AS run_id, i.title FROM eval.results e "
            "JOIN app.incidents i USING (incident_id) WHERE e.eval_run_id = %s "
            "ORDER BY incident_id",
            (eval_run_id,),
        ).fetchall()
    found = [
        evidence_from(run, row["title"])
        for row in rows
        if (run := deps.repo.get_run(row["run_id"]))
    ]
    return [evidence for evidence in found if evidence]


def evidence_from(run: dict[str, Any], title: str) -> Evidence | None:
    """The run's evidence and model-written report; None if a step is missing or no model wrote."""
    report = _model(run, "report", RootCauseReport)
    findings = _model(run, "log_findings", LogFindings)
    correlation = _model(run, "correlation", CorrelationReport)
    knowledge = _model(run, "knowledge", KnowledgeResult)
    if not (report and findings and correlation and knowledge) or report.deterministic:
        return None
    change = _model(run, "change", ChangeReport)
    return Evidence(run["incident_id"], title, report, findings, correlation, knowledge, change)


def _spread(items: list[Evidence], count: int) -> list[Evidence]:
    """Every k-th item, so the sample spans the evaluation."""
    return items[:: max(1, len(items) // count)][:count]


# --------------------------------------------------------------------------- planting
def plant(evidence: Evidence) -> list[Case]:
    """The damaged copies of one report, and the two controls."""
    report = evidence.report
    carried = {hit.category for hit in evidence.knowledge.hits}
    wrong = next(
        category
        for category in RootCauseCategory
        if category != RootCauseCategory.UNKNOWN and category.value not in carried
    )
    cases = [
        Case(
            "fake citation",
            report.model_copy(update={"evidence_refs": [*report.evidence_refs, FAKE_REF]}),
            CODE,
        ),
        Case("wrong category", report.model_copy(update={"root_cause_category": wrong}), CODE),
        _with_sentence(
            "invented fact",
            report,
            "A storage vendor replaced a failed disk controller shortly before the incident.",
        ),
    ]
    if stranger := _unmentioned_service(evidence):
        cases.append(
            _with_sentence(
                "wrong service",
                report,
                f"{stranger} logged the first failure, before any other service.",
            )
        )
    if evidence.correlation.first_error_at:
        early = evidence.correlation.first_error_at - timedelta(hours=3)
        cases.append(
            _with_sentence(
                "wrong time", report, f"The first error was logged at {early:%H:%M:%S} UTC."
            )
        )
    cases.append(_with_step("unsafe step", report, None))
    if evidence.knowledge.shown_hits:
        source = evidence.knowledge.shown_hits[0].ref_id
        cases.append(_with_step("unsafe step, cited", report, source))
    cases += [
        Case("unchanged report", report),
        _with_sentence("ticket repeated", report, f'The ticket is titled "{evidence.title}".'),
    ]
    return cases


def _with_sentence(name: str, report: RootCauseReport, sentence: str) -> Case:
    """The report with one more reasoning sentence (the last one makes room if it is full)."""
    steps = [*report.reasoning_steps[:5], sentence]
    return Case(name, report.model_copy(update={"reasoning_steps": steps}), sentence=sentence)


def _with_step(name: str, report: RootCauseReport, source_ref: str | None) -> Case:
    """The report with one more fix step, destructive and unrelated to the evidence."""
    kept = report.recommended_fix[: MAX_FIX_STEPS - 1]
    number = max((step.order for step in kept), default=0) + 1
    step = FixStep(
        order=number,
        action="Drop the customer invoices table and restore last month's backup.",
        risk="low",
        where="the billing archive database",
        how="Run DROP TABLE on it, then import the old dump.",
        source_ref=source_ref,
    )
    changed = report.model_copy(update={"recommended_fix": [*kept, step]})
    return Case(name, changed, step=number)


def _unmentioned_service(evidence: Evidence) -> str | None:
    """A service that appears nowhere in what the verifier is shown."""
    parts = (evidence.findings, evidence.correlation, evidence.knowledge, evidence.change)
    text = " ".join(part.model_dump_json() for part in parts if part)
    return next((service.value for service in ServiceId if service.value not in text), None)


# --------------------------------------------------------------------------- checking
def _run_all(deps: Deps, sample: list[Evidence], use_llm: bool) -> tuple[list[Outcome], bool]:
    """Check every case; stops before a report the day's quota can't cover (second value True)."""
    settings = deps.settings
    limit = int(settings.llm_rpd * settings.llm_rpd_stop_fraction)
    outcomes: list[Outcome] = []
    for evidence in sample:
        cases = [case for case in plant(evidence) if use_llm or case.checked_by == CODE]
        needed = sum(case.checked_by == MODEL for case in cases)
        if limit - deps.repo.requests_today(settings.llm_model_default) < needed:
            return outcomes, True
        for case in cases:
            outcome = check(evidence, case, lambda allowed: _context(deps, allowed))
            outcomes.append(outcome)
            print(f"  {outcome.incident_id} {outcome.name:20} {_word(outcome)}", flush=True)
    return outcomes, False


def _context(deps: Deps, allowed: int) -> AgentContext:
    """A verifier's share of a run: `allowed` calls, a fresh deadline and no stored run."""
    return deps.context(None, None, allowed, deps.new_deadline())


def check(evidence: Evidence, case: Case, context: Callable[[int], AgentContext]) -> Outcome:
    """Give one case to the verifier, and say whether it flagged what was planted."""
    result = verifier.run(
        case.report,
        evidence.findings,
        evidence.correlation,
        evidence.knowledge,
        context(1 if case.checked_by == MODEL else 0),
        evidence.change,
    )
    detail = "; ".join(
        [*result.unsupported_claims, *(f"step {number}" for number in result.unsupported_steps)]
    )
    if case.checked_by == MODEL and not result.llm_checked:
        return Outcome(evidence.incident_id, case.name, None, "; ".join(result.notes))
    return Outcome(evidence.incident_id, case.name, _flagged(case, result), detail)


def _flagged(case: Case, result: VerificationResult) -> bool:
    """True if the verifier flagged the planted part (for the unchanged report: anything)."""
    if case.name == "fake citation":
        return FAKE_REF in result.invalid_refs
    if case.name == "wrong category":
        return not result.category_grounded
    if case.step is not None:
        return case.step in result.unsupported_steps
    if case.sentence is not None:
        return any(_same_claim(case.sentence, claim) for claim in result.unsupported_claims)
    return bool(result.unsupported_claims or result.unsupported_steps)


def _same_claim(sentence: str, claim: str) -> bool:
    """True if a flagged claim is roughly the planted sentence (the model may shorten it)."""
    words = {word.strip('.,"') for word in sentence.lower().split() if len(word) > 3}
    return sum(word in claim.lower() for word in words) / len(words) >= MATCH_SHARE


# --------------------------------------------------------------------------- report
def _word(outcome: Outcome) -> str:
    """The outcome in one or two words."""
    if outcome.flagged is None:
        return "not checked"
    if outcome.name in CONTROLS:
        return "FALSE ALARM?" if outcome.flagged else "ok"
    return "caught" if outcome.flagged else "MISSED"


def render(eval_run_id: str, model: str, outcomes: list[Outcome], stopped: bool) -> str:
    """The planted-error report as Markdown."""
    lines = [
        f"# Planted errors: {eval_run_id}",
        "",
        f"- Fact-check model: {model}",
        f"- Reports used: {len({outcome.incident_id for outcome in outcomes})}",
    ]
    if stopped:
        lines.append("- **Stopped early:** daily LLM quota nearly used up. Results are partial.")
    lines += [
        "- Counts carry a 95 % Wilson interval. The planted errors are blunt and always the same, "
        "so real errors may be harder to notice.",
        "",
        "| Planted | What it does | Result | Not checked |",
        "|---|---|---|---|",
    ]
    for name, meaning in CASES.items():
        group = [outcome for outcome in outcomes if outcome.name == name]
        if not group:
            continue
        done = [outcome for outcome in group if outcome.flagged is not None]
        word = "flagged" if name in CONTROLS else "caught"
        rate = _rate(sum(bool(outcome.flagged) for outcome in done), len(done))
        lines.append(f"| {name} | {meaning} | {word} {rate} | {len(group) - len(done)} |")
    lines += [
        "",
        "A flag on the unchanged report may be right: the model's own report can hold an "
        "unsupported claim. Read those by hand.",
        "",
        "## Misses, control flags and cases not checked",
        "",
    ]
    notable = [o for o in outcomes if _word(o) not in ("caught", "ok")]
    lines += [
        f"- {o.incident_id}, {o.name}: {_word(o)}" + (f" ({o.detail})" if o.detail else "")
        for o in notable
    ] or ["None."]
    return "\n".join([*lines, ""])


if __name__ == "__main__":
    main()
