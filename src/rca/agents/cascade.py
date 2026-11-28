"""Cascade Analyzer (on demand, deterministic): how did the failure propagate?

Walks from the origin up through its callers, keeping only services that actually failed,
to give the propagation chain (origin first, edge last) and the blast radius.
"""

from rca.agents.context import AgentContext
from rca.schemas.findings import CorrelationReport
from rca.schemas.state import CascadeReport
from rca.taxonomy import ServiceId

AGENT = "cascade_analyzer"


def run(corr: CorrelationReport, ctx: AgentContext) -> CascadeReport:
    graph = ctx.tools.call(AGENT, "get_service_graph", {}, ctx.step_id)
    callers: dict[str, list[str]] = {}
    for svc in graph:
        for dep in svc["depends_on"]:
            callers.setdefault(dep, []).append(svc["service"])
    failing = [t.service.value for t in corr.timeline]
    origin = corr.origin_service
    if origin is None:
        return CascadeReport(blast_radius=[ServiceId(s) for s in dict.fromkeys(failing)])

    chain = [origin.value]
    current = origin.value
    while True:  # follow the failing caller that failed earliest
        up = [c for c in callers.get(current, []) if c in failing and c not in chain]
        if not up:
            break
        current = min(up, key=failing.index)
        chain.append(current)
    radius = list(dict.fromkeys([*chain, *failing]))
    first_dep = ServiceId(chain[0]) if chain else None
    return CascadeReport(
        chain=[ServiceId(s) for s in chain],
        blast_radius=[ServiceId(s) for s in radius],
        first_failing_dependency=first_dep,
    )
