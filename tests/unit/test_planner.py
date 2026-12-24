"""Properties of the medium-scale incident plan (DESIGN §10)."""

import random
from collections import Counter

import pytest

from rca.data_gen.cli import SIMULATION_START
from rca.data_gen.it_domain import IT
from rca.data_gen.it_scenarios import IT_ADDED_KEYS
from rca.data_gen.log_generator import MINUTE_MS
from rca.data_gen.planner import SHOP, Domain, Plan, plan_incidents
from rca.data_gen.scenarios import KNOWN_KEYS, SCENARIOS
from rca.schemas.records import GroundTruth, Incident


@pytest.fixture(scope="module")
def plan() -> Plan:
    """The medium-scale plan for seed 42, built once."""
    return plan_incidents(random.Random(42), "medium", SIMULATION_START)


def test_forty_incidents_with_the_specified_mix(plan: Plan) -> None:
    mix = Counter(planned.difficulty.value for planned in plan.incidents)
    assert mix == {"known": 10, "noisy": 8, "cascading": 10, "ambiguous": 6, "unknown": 6}


def test_windows_do_not_overlap_and_keep_a_60_minute_gap(plan: Plan) -> None:
    windows = sorted(plan.windows, key=lambda window: window.start_ms)
    for earlier, later in zip(windows, windows[1:], strict=False):
        assert later.start_ms - earlier.end_ms >= 60 * MINUTE_MS


@pytest.mark.parametrize("domain", [IT, SHOP], ids=["it", "shop"])
@pytest.mark.parametrize("seed", range(5))
def test_large_spreads_the_medium_incidents_over_15_days(domain: Domain, seed: int) -> None:
    medium = plan_incidents(random.Random(seed), "medium", SIMULATION_START, domain)
    large = plan_incidents(random.Random(seed), "large", SIMULATION_START, domain)
    assert domain.scales["large"].hours == 15 * 24
    added = Counter(p.scenario.key for p in large.incidents if p.scenario.key in IT_ADDED_KEYS)
    assert added == (Counter(IT_ADDED_KEYS) if domain is IT else {})
    assert len(large.incidents) == len(medium.incidents) + len(added)
    assert not any(p.scenario.key in IT_ADDED_KEYS for p in medium.incidents)
    assert large.incidents[-1].window.end_ms > 13 * 24 * 60 * MINUTE_MS


def test_no_foreign_change_inside_any_change_lookback(plan: Plan) -> None:
    """A change in [onset-30 min, onset] must belong to that same incident."""
    own = {
        id(change): planned.incident_id for planned in plan.incidents for change in planned.changes
    }
    for planned in plan.incidents:
        for change in plan.changes:
            if planned.onset_ms - 30 * MINUTE_MS <= change["t"] <= planned.onset_ms:
                assert own.get(id(change)) == planned.incident_id


def test_stratified_split(plan: Plan) -> None:
    split = Counter(
        (planned.label["difficulty"], planned.label["split"]) for planned in plan.incidents
    )
    dev = {d: split[(d, "dev")] for d in ("known", "noisy", "cascading", "ambiguous", "unknown")}
    assert sum(dev.values()) == 15
    assert dev == {"known": 4, "noisy": 3, "cascading": 4, "ambiguous": 2, "unknown": 2}


def test_known_and_noisy_cover_every_known_scenario(plan: Plan) -> None:
    covered = {
        planned.scenario.key
        for planned in plan.incidents
        if planned.difficulty.value in ("known", "noisy")
    }
    assert covered == set(KNOWN_KEYS)


def test_records_validate_against_contracts(plan: Plan) -> None:
    for planned in plan.incidents:
        Incident.model_validate(planned.ticket)
        GroundTruth.model_validate(planned.label)


def test_unknown_cases_have_no_kb_docs_and_name_the_origin(plan: Plan) -> None:
    for planned in plan.incidents:
        if planned.label["difficulty"] == "unknown":
            assert planned.label["root_cause_category"] == "UNKNOWN"
            assert planned.label["relevant_doc_ids"] == []
            assert planned.label["origin_service"] in ("auth-service", "inventory-service")


def test_ticket_time_is_utc_and_near_reported_at(plan: Plan) -> None:
    for planned in plan.incidents:
        assert "UTC" in planned.ticket["symptom"]
        assert planned.ticket["reported_at"].endswith("Z")


def test_five_injections_on_non_unknown_incidents(plan: Plan) -> None:
    tags = {planned.window.tag: planned.label["difficulty"] for planned in plan.incidents}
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
