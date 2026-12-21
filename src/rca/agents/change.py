"""Change Analyzer (runs on demand, deterministic): could a deploy or config change be involved?

Looks for changes on the suspected services between `change_lookback_min` before the first error
and the first error itself. A change on the origin service is "high" relevance; anything else is
"low". Low-relevance changes are still listed, so the engineer can see a red-herring deploy was
noticed and ruled out.
"""

from datetime import timedelta
from typing import Any

from rca.agents.context import AgentContext
from rca.schemas.findings import CorrelationReport, LogFindings
from rca.schemas.knowledge import ChangeCandidate, ChangeReport
from rca.taxonomy import ServiceId

AGENT = "change_analyzer"


def suspected(findings: LogFindings, correlation: CorrelationReport) -> list[ServiceId]:
    """The origin first, then every service that failed or that log analysis pointed at."""
    services = [correlation.origin_service] if correlation.origin_service else []
    services += [entry.service for entry in correlation.timeline]
    services += list(findings.suspected_services)
    return list(dict.fromkeys(services))


def run(findings: LogFindings, correlation: CorrelationReport, ctx: AgentContext) -> ChangeReport:
    """Changes on the suspected services in the lookback before the first error, ranked."""
    first_error = correlation.first_error_at or findings.window_start
    lookback_start = first_error - timedelta(minutes=ctx.settings.change_lookback_min)
    services = suspected(findings, correlation)
    changes = ctx.tools.call(
        AGENT,
        "get_deploy_events",
        {
            "start": lookback_start,
            "end": first_error,
            "services": [service.value for service in services],
        },
        ctx.step_id,
    )
    origin = correlation.origin_service.value if correlation.origin_service else None
    candidates = [
        ChangeCandidate(
            change_id=change["change_id"],
            service=ServiceId(change["service"]),
            change_type=change["change_type"],
            ts=change["ts"],
            minutes_before_first_error=round((first_error - change["ts"]).total_seconds() / 60, 1),
            summary=_describe(change),
            relevance="high" if change["service"] == origin else "low",
        )
        for change in changes
    ]
    candidates.sort(key=lambda c: (c.relevance != "high", c.minutes_before_first_error))
    return ChangeReport(candidates=candidates[:5], top=candidates[0] if candidates else None)


def _describe(change: dict[str, Any]) -> str:
    """One line describing a change, e.g. "deploy 2.14.0; config DB_POOL_MAX: 50 -> 10"."""
    details = change.get("details") or {}
    version = f" {change['version']}" if change.get("version") else ""
    parts = [f"{change['change_type']}{version}"]
    if "config_diff" in details:
        parts.append(f"config {_config_text(details['config_diff'])}")
    for key in ("notes", "migration", "flag", "key_set"):
        if key in details:
            parts.append(f"{key} {details[key]}")
    return "; ".join(parts)[:300]


def _config_text(diff: Any) -> str:
    """Settings as "name: old -> new"; a value that is not an [old, new] pair is shown as it is."""
    if not isinstance(diff, dict):
        return str(diff)
    return ", ".join(
        f"{key}: {value[0]} -> {value[1]}"
        if isinstance(value, list) and len(value) == 2
        else f"{key}: {value}"
        for key, value in diff.items()
    )
