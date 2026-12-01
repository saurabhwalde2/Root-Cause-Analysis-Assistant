"""The generated log wording stays readable without breaking what the agents rely on."""

import re

import pytest

from rca.agents.correlation import _BLAME_IN_MESSAGE
from rca.data_gen.log_generator import DEFAULT_ECHO
from rca.data_gen.scenarios import GW_502, GW_503, ORD_TIMEOUT, SCENARIOS, Echo
from rca.security.guards import is_suspicious


def _messages() -> list[str]:
    """Every fault and caller message template in the scenarios, placeholders filled."""
    values = {"child": "payment-service", "ms": 5000, "pool": 10, "waiting": 30}
    values |= {"kid": "k-2026-11", "skew": 90}
    texts = []
    for scenario in SCENARIOS.values():
        if scenario.fault.message:
            texts.append(scenario.fault.message.format(**values))
        texts += [echo.message.format(**values) for echo in scenario.fault.echoes.values()]
    return texts


@pytest.mark.parametrize("echo", [GW_502, GW_503, ORD_TIMEOUT, DEFAULT_ECHO])
def test_caller_messages_still_name_the_failing_service(echo: Echo) -> None:
    match = _BLAME_IN_MESSAGE.search(echo.message.format(child="payment-service", ms=5000))
    assert match is not None and match.group(1) == "payment-service"


def test_no_generated_message_looks_like_an_injection() -> None:
    assert not [text for text in _messages() if is_suspicious(text)]


def test_messages_are_sentences_with_spaced_units() -> None:
    for text in _messages():
        assert text[0].isupper(), text
        assert not re.search(r"\d(ms|s)\b", text), text  # "5000 ms", not "5000ms"
