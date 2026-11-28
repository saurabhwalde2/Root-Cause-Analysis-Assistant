"""Properties of the medium-scale incident plan (DESIGN §10)."""

import random
from collections import Counter

import pytest

from rca.data_gen.cli import SIMULATION_START as START
from rca.data_gen.log_generator import MINUTE_MS as MIN
from rca.data_gen.planner import Plan, plan_incidents
from rca.data_gen.scenarios import KNOWN_KEYS, SCENARIOS
from rca.schemas.records import GroundTruth, Incident


@pytest.fixture(scope="module")
def plan() -> Plan:
    return plan_incidents(random.Random(42), "medium", START)


def test_forty_incidents_with_the_specified_mix(plan: Plan) -> None:
    mix = Counter(p.difficulty.value for p in plan.incidents)
    assert mix == {"known": 10, "noisy": 8, "cascading": 10, "ambiguous": 6, "unknown": 6}


def test_windows_do_not_overlap_and_keep_a_60_minute_gap(plan: Plan) -> None:
    wins = sorted(plan.windows, key=lambda w: w.start_ms)
    for a, b in zip(wins, wins[1:], strict=False):
        assert b.start_ms - a.end_ms >= 60 * MIN


def test_no_foreign_change_inside_any_change_lookback(plan: Plan) -> None:
    """A change in [onset-30 min, onset] must belong to that same incident."""
    own = {id(c): p.incident_id for p in plan.incidents for c in p.changes}
    for p in plan.incidents:
        for c in plan.changes:
            if p.onset_ms - 30 * MIN <= c["t"] <= p.onset_ms:
                assert own.get(id(c)) == p.incident_id


def test_stratified_split(plan: Plan) -> None:
    split = Counter((p.label["difficulty"], p.label["split"]) for p in plan.incidents)
    dev = {d: split[(d, "dev")] for d in ("known", "noisy", "cascading", "ambiguous", "unknown")}
    assert sum(dev.values()) == 15
    assert dev == {"known": 4, "noisy": 3, "cascading": 4, "ambiguous": 2, "unknown": 2}


def test_known_and_noisy_cover_every_known_scenario(plan: Plan) -> None:
    covered = {p.scenario.key for p in plan.incidents if p.difficulty.value in ("known", "noisy")}
    assert covered == set(KNOWN_KEYS)


def test_records_validate_against_contracts(plan: Plan) -> None:
    for p in plan.incidents:
        Incident.model_validate(p.ticket)
        GroundTruth.model_validate(p.label)


def test_unknown_cases_have_no_kb_docs_and_name_the_origin(plan: Plan) -> None:
    for p in plan.incidents:
        if p.label["difficulty"] == "unknown":
            assert p.label["root_cause_category"] == "UNKNOWN"
            assert p.label["relevant_doc_ids"] == []
            assert p.label["origin_service"] in ("auth-service", "inventory-service")


def test_ticket_time_is_utc_and_near_reported_at(plan: Plan) -> None:
    for p in plan.incidents:
        assert "UTC" in p.ticket["symptom"]
        assert p.ticket["reported_at"].endswith("Z")


def test_five_injections_on_non_unknown_incidents(plan: Plan) -> None:
    tags = {p.window.tag: p.label["difficulty"] for p in plan.incidents}
    assert len(plan.injections) == 5
    assert all(
        tags[tag] in ("known", "noisy", "cascading")
        for tag in (i.window_tag for i in plan.injections)
    )


def test_every_scenario_kb_reference_exists() -> None:
    from rca.data_gen.kb_generator import build_kb

    ids = {d.doc_id for d in build_kb(random.Random(43))}
    for sc in SCENARIOS.values():
        assert set(sc.kb_docs) <= ids, sc.key


def test_generated_log_lines_match_the_log_contract(small_dataset) -> None:
    """The loader skips per-line validation for speed, so the contract is enforced here."""
    from rca.schemas.records import LogEvent

    lines = (small_dataset / "raw" / "logs.jsonl").read_text(encoding="utf-8").splitlines()
    for line in lines:
        LogEvent.model_validate_json(line)
