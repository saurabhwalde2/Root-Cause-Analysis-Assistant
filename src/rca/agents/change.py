"""Change Analyzer (on demand, deterministic): which deploys or config changes could be involved?

Looks for changes on the suspected services in [first error - lookback, first error]. A change
on the origin service itself is "high" relevance; anything else is "low" (it is listed so the
engineer sees it, and so red-herring deploys are visibly ruled out).
"""

from datetime import timedelta
from typing import Any

from rca.agents.context import AgentContext
from rca.schemas.findings import CorrelationReport, LogFindings
from rca.schemas.knowledge import ChangeCandidate, ChangeReport
from rca.taxonomy import ServiceId

AGENT = "change_analyzer"


def suspected(findings: LogFindings, corr: CorrelationReport) -> list[ServiceId]:
    out = [corr.origin_service] if corr.origin_service else []
    out += [t.service for t in corr.timeline] + list(findings.suspected_services)
    return list(dict.fromkeys(s for s in out if s))


def run(findings: LogFindings, corr: CorrelationReport, ctx: AgentContext) -> ChangeReport:
    anchor = corr.first_error_at or findings.window_start
    start = anchor - timedelta(minutes=ctx.settings.change_lookback_min)
    services = suspected(findings, corr)
    rows = ctx.tools.call(
        AGENT,
        "get_deploy_events",
        {"start": start, "end": anchor, "services": [s.value for s in services]},
        ctx.step_id,
    )
    candidates = []
    for r in rows:
        minutes = (anchor - r["ts"]).total_seconds() / 60
        candidates.append(
            ChangeCandidate(
                change_id=r["change_id"],
                service=ServiceId(r["service"]),
                change_type=r["change_type"],
                ts=r["ts"],
                minutes_before_first_error=round(minutes, 1),
                summary=_describe(r),
                relevance="high" if r["service"] == (corr.origin_service or "") else "low",
            )
        )
    candidates.sort(key=lambda c: (c.relevance != "high", c.minutes_before_first_error))
    top = candidates[0] if candidates else None
    return ChangeReport(candidates=candidates[:5], top=top)


def _describe(r: dict[str, Any]) -> str:
    d = r.get("details") or {}
    parts = [f"{r['change_type']}" + (f" {r['version']}" if r.get("version") else "")]
    if "config_diff" in d:
        diffs = [f"{k}: {old} -> {new}" for k, (old, new) in d["config_diff"].items()]
        parts.append("config " + ", ".join(diffs))
    for key in ("notes", "migration", "flag", "key_set"):
        if key in d:
            parts.append(f"{key} {d[key]}")
    return "; ".join(parts)[:300]
