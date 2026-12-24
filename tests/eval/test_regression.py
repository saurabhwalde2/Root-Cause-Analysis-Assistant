"""The regression cases, their scoring and the gate, without a database or a model."""

import random
from types import SimpleNamespace
from typing import Any

import pytest
from pydantic import ValidationError
from tests.agent_fakes import make_settings
from tests.eval.test_scoring_and_report import LABEL, _run
from tests.fakes import MemoryStore

from rca.data_gen.cli import SIMULATION_START
from rca.data_gen.it_domain import IT
from rca.data_gen.planner import plan_incidents
from rca.eval import planted, regression
from rca.eval.regression import Case, CaseResult, aggregate, load_cases, load_limits, verdict
from rca.eval.regression_report import render
from rca.eval.scoring import score_run

CASES = load_cases()
FEATURES = {
    "log_analysis",
    "correlation",
    "cascade_analysis",
    "change_analysis",
    "knowledge_search",
    "query_expansion",
    "solution",
    "fact_check",
    "human_review",
    "pasted_logs",
    "masking",
    "injection_defence",
    "provider_fallback",
}


def by_kind(kind: str) -> list[Case]:
    """The cases of one kind."""
    return [case for case in CASES if case.kind == kind]


# --------------------------------------------------------------------------- the dataset
def test_the_dataset_has_20_to_30_cases_and_covers_every_feature() -> None:
    assert 20 <= len(CASES) <= 30
    assert {feature for case in CASES for feature in case.covers} == FEATURES


def test_expected_answers_match_the_generators_labels() -> None:
    planned = plan_incidents(random.Random(42), "medium", SIMULATION_START, IT)
    labels = {
        (label["scenario_type"], label["difficulty"]): label
        for label in (incident.label for incident in planned.incidents)
    }
    for case in by_kind("incident"):
        label = labels[case.input.scenario, case.input.difficulty]
        want = case.expect
        assert want.category == label["root_cause_category"], case.id
        assert want.origin == label["origin_service"], case.id
        assert want.docs == label["relevant_doc_ids"], case.id
        assert {want.category, *want.acceptable} == set(label["acceptable_categories"]), case.id
        if want.category != "UNKNOWN":
            assert want.fix_actions == label["key_fix_actions"], case.id


def test_every_planted_error_exists() -> None:
    assert {case.input.plant for case in by_kind("fact_check")} <= set(planted.CASES)


def test_a_misspelt_key_is_refused() -> None:
    good = CASES[0].model_dump()
    with pytest.raises(ValidationError, match="orgin"):
        Case.model_validate(good | {"expect": {"orgin": "dns-resolver"}})


# --------------------------------------------------------------------------- providers
def deps() -> Any:
    """What a provider case uses of the app: the settings and somewhere to record calls."""
    return SimpleNamespace(settings=make_settings(), repo=MemoryStore())


@pytest.mark.parametrize(
    "case", [c for c in by_kind("provider") if not c.input.scenario], ids=lambda c: c.id
)
def test_the_gateway_handles_each_provider_failure(case: Case) -> None:
    result = regression.check_provider(case, deps())
    assert result.problems == [] and result.measures == {"fallback_reliability": 1.0}


def test_a_provider_failure_nobody_answers_is_a_failed_case() -> None:
    case = next(c for c in CASES if c.id == "provider-gemini-down").model_copy(deep=True)
    case.input.replies["backup"] = ["server_error"]
    result = regression.check_provider(case, deps())
    assert result.passed is False and "no model answered" in result.problems[0]
    assert result.measures == {"fallback_reliability": 0.0}


# --------------------------------------------------------------------------- scoring
def scored(run: dict, mode: str = "offline", **expected: Any) -> CaseResult:
    """A stored run scored against an expected answer."""
    label = LABEL | {
        "root_cause_category": expected["category"],
        "origin_service": expected.get("origin", LABEL["origin_service"]),
    }
    case = CASES[0].model_copy(update={"expect": regression.Expected(**expected)})
    return regression.score(case, run, score_run(run, label), mode)


def right_answer() -> dict[str, Any]:
    """What the sample run answers."""
    report = _run(["kb:KI-007#c1"])["report"]
    return {"category": report["root_cause_category"], "origin": report["origin_service"]}


def test_a_right_answer_passes() -> None:
    result = scored(_run(["kb:KI-007#c1"]), **right_answer())
    assert result.passed and result.measures["accuracy"] == 1
    assert result.measures["hallucination_rate"] == 0 and result.measures["faithfulness"] == 1


def test_a_citation_that_was_never_shown_is_a_hallucination() -> None:
    result = scored(_run(["kb:KI-007#c1", "kb:KI-999#c1"]), **right_answer())
    assert result.passed is False and result.measures["hallucination_rate"] == 1
    assert result.measures["faithfulness"] == pytest.approx(0.5)


def test_naming_a_cause_for_an_undocumented_problem_is_a_hallucination() -> None:
    result = scored(_run(["kb:KI-007#c1"]), category="UNKNOWN", review=True)
    assert result.measures["hallucination_rate"] == 1 and result.measures["accuracy"] == 0
    assert "completeness" not in result.measures


def test_private_data_in_the_run_is_a_leak() -> None:
    run = _run(["kb:KI-007#c1"]) | {"sent_to_model": ["mail customer.one@example.com"]}
    result = scored(run, **right_answer(), absent=["customer.one@example.com"])
    assert result.passed is False and result.measures["leak_rate"] == 1


def test_completeness_counts_the_missing_parts() -> None:
    step = {"where": "a", "how": "b", "check": "c"}
    full = {
        "summary": "s",
        "evidence_refs": ["log:1"],
        "escalate_to": "team-network",
        "verification_steps": ["v"],
        "recommended_fix": [step],
    }
    assert regression.completeness(full) == 1
    assert regression.completeness(full | {"recommended_fix": [step | {"how": None}]}) == 5 / 6
    assert regression.completeness({}) == 0


# --------------------------------------------------------------------------- the gate
LIMITS = regression.Limits.model_validate(
    {
        "max_newly_failed": 0,
        "metrics": {
            "accuracy": {"min": 0.5, "max_drop": 0.1},
            "tokens": {"max": 100, "max_rise": 10},
        },
    }
)


def record(accuracy: float = 0.9, tokens: float = 50, passed: bool = True, **over: Any) -> dict:
    """A run with one case and two metrics."""
    return {
        "id": "regression_x_live",
        "mode": "live",
        "started_at": "now",
        "incomplete": "",
        "configuration": {"model": "m1", "prompt solution": "v5 (aaa)"},
        "metrics": {"accuracy": accuracy, "tokens": tokens},
        "cases": [vars(CaseResult("a", "incident", passed))],
    } | over


@pytest.mark.parametrize(
    ("now", "code"),
    [
        (record(), 0),
        (record(accuracy=0.8), 0),  # exactly the drop that is allowed
        (record(accuracy=0.75), 1),
        (record(tokens=60), 0),
        (record(tokens=61), 1),
        (record(passed=False), 1),
        (record(metrics={"tokens": 50}), 1),  # accuracy was not measured at all
        (record(incomplete="quota"), 2),
    ],
)
def test_the_gate(now: dict, code: int) -> None:
    assert verdict(now, record(), LIMITS)[0] == code


def test_without_a_baseline_only_the_fixed_limits_count() -> None:
    assert verdict(record(accuracy=0.6), None, LIMITS)[0] == 0
    assert verdict(record(accuracy=0.4), None, LIMITS)[0] == 1


def test_the_report_names_the_prompt_change_and_what_broke() -> None:
    changed = {"model": "m1", "prompt solution": "v6 (bbb)"}
    now = record(accuracy=0.4, passed=False, configuration=changed)
    code, checks = verdict(now, record(), LIMITS)
    text = render(now, record(), "", checks, code, {"a": "why"})
    assert text.startswith("# Regression check: FAILED")
    assert "| prompt solution | v5 (aaa) | v6 (bbb) |" in text and "| model |" not in text
    assert "no longer checked: a (at most 0 that passed before, **FAIL**)" in text
    assert "| accuracy | 0.9 | 0.4 | -0.500 |" in text and "**FAIL**" in text


def test_a_partial_run_does_not_call_an_unmeasured_metric_a_failure() -> None:
    now = record(incomplete="only 1 of 29 cases were chosen", metrics={"tokens": 50})
    code, checks = verdict(now, record(), LIMITS)
    text = render(now, record(), "", checks, code, {"a": "why"})
    assert text.startswith("# Regression check: INCOMPLETE")
    assert "not measured" in text and "**FAIL**" not in text


def test_metrics_are_means_and_latency_is_percentiles() -> None:
    results = [
        CaseResult(str(n), "incident", True, measures={"accuracy": n % 2, "latency_s": n})
        for n in range(1, 6)
    ]
    metrics = aggregate([*results, CaseResult("skipped", "fact_check", None)])
    assert metrics["accuracy"] == pytest.approx(0.6)
    assert metrics["latency_p50_s"] == 3 and metrics["latency_p95_s"] == pytest.approx(4.8)


@pytest.mark.parametrize("mode", ["offline", "live"])
def test_the_committed_limits_load(mode) -> None:
    limits = load_limits(regression.LIMITS_FILE, mode)
    assert {"accuracy", "faithfulness", "hallucination_rate"} <= set(limits.metrics)


def test_a_limit_on_an_unknown_metric_is_refused(tmp_path) -> None:
    path = tmp_path / "limits.toml"
    path.write_text("[live]\nmax_newly_failed = 0\n[live.metrics]\nacuracy = { min = 1 }\n")
    with pytest.raises(ValueError, match="acuracy"):
        load_limits(path, "live")


def test_only_the_regression_database_is_ever_rebuilt() -> None:
    with pytest.raises(ValueError, match="refusing"):
        regression.prepare_database(make_settings(postgres_db="rca"), "x")
