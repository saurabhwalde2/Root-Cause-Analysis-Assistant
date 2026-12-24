"""The internal IT dataset: incident mix, labels, knowledge-base links and log wording."""

import random
import re
from collections import Counter

import pytest

from rca.agents.correlation import _BLAME_IN_MESSAGE
from rca.data_gen.cli import SIMULATION_START
from rca.data_gen.it_domain import IT
from rca.data_gen.it_kb import build_it_kb
from rca.data_gen.it_scenarios import IT_LOOK_ALIKE_KEYS, IT_SCENARIOS
from rca.data_gen.planner import Plan, plan_incidents
from rca.security.guards import is_suspicious
from rca.taxonomy import SERVICES, ServiceId


@pytest.fixture(scope="module")
def plan() -> Plan:
    """The medium-scale IT plan for seed 42."""
    return plan_incidents(random.Random(42), "medium", SIMULATION_START, IT)


def test_fifty_two_incidents_with_a_mixed_difficulty(plan: Plan) -> None:
    mix = Counter(planned.difficulty.value for planned in plan.incidents)
    assert mix == {"known": 14, "noisy": 10, "cascading": 12, "ambiguous": 8, "unknown": 8}


def test_every_label_is_in_the_it_split_and_names_an_it_service(plan: Plan) -> None:
    labels = [planned.label for planned in plan.incidents]
    assert {label["split"] for label in labels} == {"it"}
    origins = {label["origin_service"] for label in labels if label["origin_service"]}
    assert all(SERVICES[ServiceId(origin)].domain == "it" for origin in origins)


def test_every_scenario_kb_reference_exists_and_ids_are_unique() -> None:
    ids = [doc.doc_id for doc in build_it_kb(random.Random(43))]
    assert len(ids) == len(set(ids))
    for scenario in IT_SCENARIOS.values():
        assert set(scenario.kb_docs) <= set(ids), scenario.key


@pytest.mark.parametrize("key", IT_LOOK_ALIKE_KEYS)
def test_look_alike_codes_point_at_another_known_issue(key: str) -> None:
    """Exact code matching alone must lead to the wrong document; the right one needs reading."""
    docs = {doc.doc_id: doc for doc in build_it_kb(random.Random(43))}
    scenario = IT_SCENARIOS[key]
    visible = {echo.code for echo in scenario.fault.echoes.values()} | {scenario.fault.code}
    visible.discard(None)
    right = docs[scenario.kb_docs[0]]
    assert not visible & set(right.error_codes)
    decoys = [
        doc
        for doc in docs.values()
        if doc.doc_type == "known_issue" and visible & set(doc.error_codes)
    ]
    assert decoys and all(doc.doc_id != right.doc_id for doc in decoys)


def _messages() -> list[str]:
    """Every IT fault and caller message template, placeholders filled."""
    values = {"child": "directory-service", "ms": 5000, "pool": 8, "waiting": 30}
    values |= {"kid": "saml-2026-11", "skew": 90}
    texts = []
    for scenario in IT_SCENARIOS.values():
        if scenario.fault.message:
            texts.append(scenario.fault.message.format(**values))
        texts += [echo.message.format(**values) for echo in scenario.fault.echoes.values()]
    return texts


def test_it_messages_are_plain_sentences_and_not_injections() -> None:
    for text in _messages():
        assert text[0].isupper(), text
        assert not re.search(r"\d(ms|s)\b", text), text
        assert not is_suspicious(text), text


def test_it_caller_echoes_that_name_a_service_still_match_the_blame_pattern() -> None:
    for scenario in IT_SCENARIOS.values():
        for echo in scenario.fault.echoes.values():
            if "{child}" not in echo.message:
                continue
            match = _BLAME_IN_MESSAGE.search(echo.message.format(child="dns-resolver", ms=5000))
            assert match is not None and match.group(1) == "dns-resolver", echo.message
