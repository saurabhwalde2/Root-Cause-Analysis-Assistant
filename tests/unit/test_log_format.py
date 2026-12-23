"""JSON log lines (RULES 23) and the tool runner's domain exceptions (RULES 22)."""

import json
import logging

import pytest
from tests.agent_fakes import make_settings
from tests.fakes import NullRecorder

from rca.errors import ToolError
from rca.log_format import JsonFormatter
from rca.tools.registry import ToolNotAllowed, ToolRunner


def record(message: str, **extra: object) -> logging.LogRecord:
    """A log record from rca.services with extra attributes."""
    entry = logging.LogRecord("rca.services", logging.INFO, __file__, 1, message, (), None)
    entry.__dict__.update(extra)
    return entry


def test_a_log_line_is_one_json_object_with_the_run_id() -> None:
    line = JsonFormatter().format(record("run started", run_id="r-1"))
    parsed = json.loads(line)
    assert parsed["message"] == "run started" and parsed["run_id"] == "r-1"
    assert parsed["level"] == "INFO" and parsed["logger"] == "rca.services" and "\n" not in line


def test_a_line_without_a_run_leaves_the_field_out() -> None:
    assert "run_id" not in json.loads(JsonFormatter().format(record("startup")))


def runner() -> ToolRunner:
    """A ToolRunner whose database must never be reached."""

    def no_database() -> None:
        """Fail the test if a call gets as far as the database."""
        raise AssertionError("a refused or invalid call must not reach the database")

    return ToolRunner(no_database, None, make_settings(), NullRecorder())


def test_a_tool_outside_the_allow_list_raises_tool_not_allowed() -> None:
    with pytest.raises(ToolNotAllowed):
        runner().call("log_analysis", "search_kb", {"query": "pool"}, None)
    assert issubclass(ToolNotAllowed, ToolError)


def test_invalid_arguments_raise_a_tool_error() -> None:
    with pytest.raises(ToolError, match="get_deploy_events"):
        runner().call("error_correlation", "get_deploy_events", {"services": ["nope"]}, None)
