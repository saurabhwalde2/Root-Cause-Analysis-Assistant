"""Cascade Analyzer (runs on demand, deterministic): how did the failure propagate?

Starting at the origin, it climbs through the services that call it, keeping only callers that
actually failed. The result is the propagation chain (origin first, edge last) and the blast
radius (every service that failed).
"""

from rca.agents.context import AgentContext
from rca.schemas.findings import CorrelationReport
from rca.schemas.state import CascadeReport
from rca.taxonomy import ServiceId

AGENT = "cascade_analyzer"


def run(correlation: CorrelationReport, ctx: AgentContext) -> CascadeReport:
    """Trace the propagation chain and blast radius from the correlation's origin."""
    catalogue = ctx.tools.call(AGENT, "get_service_graph", {}, ctx.step_id)
    direct_callers: dict[str, list[str]] = {}
    for service in catalogue:
        for dependency in service["depends_on"]:
            direct_callers.setdefault(dependency, []).append(service["service"])

    failing_in_order = [entry.service.value for entry in correlation.timeline]
    origin = correlation.origin_service
    if origin is None:
        failing = dict.fromkeys(failing_in_order)
        return CascadeReport(blast_radius=[ServiceId(name) for name in failing])

    chain = [origin.value]
    current = origin.value
    while True:  # follow the failing caller that failed earliest
        failing_callers = [
            caller
            for caller in direct_callers.get(current, [])
            if caller in failing_in_order and caller not in chain
        ]
        if not failing_callers:
            break
        current = min(failing_callers, key=failing_in_order.index)
        chain.append(current)

    blast_radius = dict.fromkeys([*chain, *failing_in_order])
    return CascadeReport(
        chain=[ServiceId(name) for name in chain],
        blast_radius=[ServiceId(name) for name in blast_radius],
    )
