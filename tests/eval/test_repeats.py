"""Repeat runs, choosing incidents, and cost per run, without a database or a model."""

import math
from contextlib import nullcontext
from types import SimpleNamespace

import pytest
from tests.agent_fakes import make_settings
from tests.eval.test_scoring_and_report import LABEL, _run

from rca.eval import run_eval
from rca.eval.metrics import list_price_usd
from rca.eval.report import EvalMeta, render_markdown
from rca.eval.scoring import IncidentResult, score_run

META = EvalMeta("it-x-llm", "it", "LLM", "now", "abc123", "m", {})


def result(incident_id: str, repeat: int = 1, **changes: object) -> IncidentResult:
    """A correct result for the incident, with any fields changed."""
    scored = score_run(_run(["kb:KI-007#c1"]), LABEL | {"incident_id": incident_id})
    scored.repeat = repeat
    for name, value in changes.items():
        setattr(scored, name, value)
    return scored


def test_repeats_are_compared_and_kept_out_of_the_overall_table() -> None:
    results = [
        result("INC-1"),
        result("INC-1", 2, confidence=0.8),
        result("INC-2"),
        result("INC-2", 2, predicted_category="UNKNOWN", top1=False, status="awaiting_review"),
    ]
    text = render_markdown(results, META)
    assert "| Top-1 (strict) | 2/2 = 100%" in text  # two incidents, not four
    assert "Incidents: 2 " in text and "Repeats: 4 runs" in text
    assert "| Same category every time | 1/2 = 50%" in text
    assert "| Same origin every time | 2/2 = 100%" in text
    assert "| Same review decision every time | 1/2 = 50%" in text
    assert "| Right category every time | 1/2 = 50%" in text
    assert "mean / max | 0.05 / 0.10 |" in text
    repeats = text.split("## Repeat runs")[1].split("\n## ")[0]
    assert "| INC-2 |" in repeats and "| INC-1 |" not in repeats


def test_a_single_run_has_no_repeat_section() -> None:
    assert "Repeat" not in render_markdown([result("INC-1")], META)


def test_each_repeat_has_its_own_id_that_still_reads_as_a_model_run() -> None:
    assert run_eval._repeat_id("it-20261224T1Z-llm", 1) == "it-20261224T1Z-llm"
    assert run_eval._repeat_id("it-20261224T1Z-llm", 3) == "it-20261224T1Z-r3-llm"


def test_only_the_named_incidents_run_and_a_wrong_id_stops() -> None:
    incidents = [{"incident_id": "INC-1"}, {"incident_id": "INC-2"}]
    assert run_eval._only(incidents, " INC-2 ,") == [{"incident_id": "INC-2"}]
    with pytest.raises(SystemExit, match="INC-9"):
        run_eval._only(incidents, "INC-1,INC-9")


def test_list_price_counts_thinking_as_output_and_never_guesses() -> None:
    price = list_price_usd("gemini-3.5-flash-lite", 1_000_000, 100_000, 100_000)
    assert price == pytest.approx(0.30 + 0.50)
    assert math.isnan(list_price_usd("some-other-model", 1, 1, 1))


def test_cost_adds_up_the_models_a_run_used(monkeypatch) -> None:
    rows = [
        ("r-a", "gemini-3.5-flash-lite", 1_000_000, 0, 0),
        ("r-a", "gemini-3.1-flash-lite", 1_000_000, 0, 0),
        ("r-b", "some-other-model", 5, 5, 5),
    ]
    conn = SimpleNamespace(execute=lambda *a: SimpleNamespace(fetchall=lambda: rows))
    monkeypatch.setattr(run_eval, "connect", lambda settings, role: nullcontext(conn))
    results = [result(f"INC-{run}", run_id=f"r-{run}") for run in "abc"]
    run_eval._add_costs(make_settings(), results)
    assert results[0].cost_usd == pytest.approx(0.55)
    assert math.isnan(results[1].cost_usd) and results[2].cost_usd == 0.0
    assert "| 0.2750 / 0.5500 (2 runs) |" in render_markdown(results, META)


@pytest.mark.parametrize(("repeat", "cached"), [(1, True), (2, False)])
def test_repeats_run_uncached_and_are_stored_separately(
    monkeypatch, tmp_path, repeat: int, cached: bool
) -> None:
    seen: list = []
    stored: list = []

    def run_all(settings, incidents, labels, use_llm, judge, repeats) -> run_eval._Outcome:
        """Stand in for the real runs."""
        seen.append((settings.llm_cache_enabled, repeats))
        return run_eval._Outcome([result("INC-1", number + 1) for number in range(repeats)])

    monkeypatch.setattr(run_eval, "get_settings", make_settings)
    monkeypatch.setattr(run_eval, "llm_configured", lambda settings: True)
    monkeypatch.setattr(run_eval, "_commit", lambda: "abc1234")
    monkeypatch.setattr(run_eval, "_load_split", lambda *a: ({}, [{"incident_id": "INC-1"}]))
    monkeypatch.setattr(run_eval, "_run_all", run_all)
    monkeypatch.setattr(run_eval, "_add_costs", lambda *a: None)
    monkeypatch.setattr(run_eval, "_llm_call_stats", lambda *a: run_eval._CallStats())
    monkeypatch.setattr(run_eval, "_store_results", lambda s, name, group: stored.append(name))
    monkeypatch.setattr(run_eval, "REPORTS_DIR", tmp_path)
    run_eval.main(["--split", "it", "--repeat", str(repeat)])
    assert seen == [(cached, repeat)]
    assert len(set(stored)) == repeat and all(name.endswith("-llm") for name in stored)
