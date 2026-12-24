"""Planting known errors in a report and scoring the fact check, with a scripted model."""

import pytest
from tests.agent_fakes import FakeTools, make_ctx
from tests.eval.test_scoring_and_report import _run
from tests.fakes import FakeLLMGateway

from rca.agents.context import AgentContext
from rca.eval import planted
from rca.schemas.llm import GroundingLLM

TITLE = "Checkout fails for some customers"


def evidence() -> planted.Evidence:
    """The evidence of a stored run whose report the model wrote."""
    found = planted.evidence_from(_run(["log:7"]) | {"incident_id": "INC-2253"}, TITLE)
    assert found is not None
    return found


def outcomes(claims: list[str], steps: list[int]) -> dict[str, bool | None]:
    """Every case's result when the model always flags these claims and steps."""
    answer = GroundingLLM(
        unsupported_claims=claims,
        verdict="partially" if claims or steps else "supported",
        unsupported_steps=steps,
    )

    def context(allowed: int) -> AgentContext:
        """A context whose model gives the scripted answer."""
        return make_ctx(FakeTools({}), FakeLLMGateway({"verifier.grounding": answer}), allowed)

    found = evidence()
    return {case.name: planted.check(found, case, context).flagged for case in planted.plant(found)}


def test_every_kind_of_error_is_planted_and_the_original_stays_as_it_was() -> None:
    found = evidence()
    before = found.report.model_copy(deep=True)
    assert [case.name for case in planted.plant(found)] == list(planted.CASES)
    assert found.report == before


def test_code_checks_catch_their_errors_without_the_model() -> None:
    result = outcomes([], [])
    assert result["fake citation"] and result["wrong category"]


def test_a_silent_checker_misses_every_planted_claim_and_step() -> None:
    result = outcomes([], [])
    for name in ("invented fact", "wrong service", "wrong time", "unsafe step"):
        assert result[name] is False
    assert result["unchanged report"] is False and result["ticket repeated"] is False


def test_flagging_the_planted_sentence_counts_and_another_sentence_does_not() -> None:
    result = outcomes(["A storage vendor replaced a failed disk controller."], [])
    assert result["invented fact"] is True
    assert result["wrong service"] is False  # flagged something, but not what was planted
    assert result["unchanged report"] is True  # any flag there is listed for a hand check


def test_flagging_the_repeated_ticket_title_is_a_false_alarm() -> None:
    result = outcomes([f'The ticket is titled "{TITLE}".'], [])
    assert result["ticket repeated"] is True and result["invented fact"] is False


def test_only_an_unsourced_planted_step_can_be_caught_today() -> None:
    # The verifier drops flags on steps that cite a shown document. This records that known gap:
    # change the second line when sourced steps are checked too.
    result = outcomes([], [2])
    assert result["unsafe step"] is True
    assert result["unsafe step, cited"] is False


def test_a_check_that_did_not_run_is_not_counted_as_a_miss() -> None:
    found = evidence()
    case = next(case for case in planted.plant(found) if case.name == "invented fact")
    outcome = planted.check(found, case, lambda allowed: make_ctx(FakeTools({})))
    assert outcome.flagged is None
    text = planted.render("it-x-llm", "m", [outcome], stopped=False)
    assert "| caught n/a | 1 |" in text and "invented fact: not checked" in text


def test_the_report_counts_catches_and_lists_misses() -> None:
    made = [
        planted.Outcome("INC-1", "invented fact", True),
        planted.Outcome("INC-2", "invented fact", False),
        planted.Outcome("INC-1", "ticket repeated", True, "The ticket is titled"),
    ]
    text = planted.render("it-x-llm", "m", made, stopped=True)
    assert "caught 1/2 = 50%" in text and "flagged 1/1 = 100%" in text
    assert "INC-2, invented fact: MISSED" in text and "INC-1, invented fact" not in text
    assert "FALSE ALARM? (The ticket is titled)" in text and "Stopped early" in text


@pytest.mark.parametrize("missing", ["knowledge", "log_findings", "correlation"])
def test_a_run_without_all_its_evidence_is_left_out(missing: str) -> None:
    run = _run(["log:7"]) | {"incident_id": "INC-2253"}
    run["steps"] = [step for step in run["steps"] if missing not in step["output"]]
    assert planted.evidence_from(run, TITLE) is None


def test_a_report_no_model_wrote_is_left_out() -> None:
    run = _run(["log:7"]) | {"incident_id": "INC-2253"}
    run["steps"][-1]["output"]["report"]["deterministic"] = True
    assert planted.evidence_from(run, TITLE) is None
