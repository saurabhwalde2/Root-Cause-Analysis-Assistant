"""Knowledge Search agent: find the known issues, postmortems and runbooks that match.

The query is built deterministically (reproducible, no quota): the origin service and its error
codes first, then the other non-benign codes, the change type if a change is suspected, and the
ticket title. "Relevant" means an exact error-code match or a top cosine at or above tau.
"""

from rca.agents.context import AgentContext
from rca.schemas.findings import CorrelationReport, LogFindings
from rca.schemas.incident import IncidentInput
from rca.schemas.knowledge import ChangeReport, KbHit, KnowledgeResult
from rca.security.guards import quarantine_text
from rca.taxonomy import ERROR_CODES

AGENT = "knowledge_search"
MAX_CODES = 6


def build_query(
    inp: IncidentInput,
    findings: LogFindings,
    corr: CorrelationReport,
    change: ChangeReport | None = None,
) -> tuple[str, list[str], str | None]:
    """Return (query text, error codes, origin's main code)."""
    origin = corr.origin_service
    origin_clusters = [c for c in findings.clusters if origin and c.service == origin]
    origin_code = next((c.error_code for c in origin_clusters if c.error_code), None)
    if origin_code is None and origin is not None:  # origin can't log: use the code blaming it
        origin_code = next(
            (
                c.error_code
                for c in findings.clusters
                if c.error_code in ERROR_CODES and ERROR_CODES[c.error_code].points_to == origin
            ),
            None,
        )
    codes: list[str] = []
    for code in [
        origin_code,
        *(t.signal for t in corr.timeline),
        *(c.error_code for c in findings.clusters),
    ]:
        if code and "-" in code and code not in codes:
            codes.append(code)
    words = [origin.value if origin else ""]
    if origin_clusters:
        words.append(quarantine_text(origin_clusters[0].sample_message)[0][:160])
    if change and change.top and change.top.relevance == "high":
        words.append(f"after {change.top.change_type}")
    words.append(inp.title)
    text = " ".join([*codes[:MAX_CODES], *[w for w in words if w]])
    return text, codes[:MAX_CODES], origin_code


def run(
    inp: IncidentInput,
    findings: LogFindings,
    corr: CorrelationReport,
    ctx: AgentContext,
    change: ChangeReport | None = None,
    query_override: str | None = None,
) -> KnowledgeResult:
    text, codes, origin_code = build_query(inp, findings, corr, change)
    if query_override:
        text = query_override
    hits: list[KbHit] = ctx.tools.call(
        AGENT, "search_kb", {"query": text[:500], "codes": codes}, ctx.step_id
    )
    top_cos = max((h.cosine for h in hits), default=0.0)
    code_match = any(h.code_match for h in hits)
    known = bool(origin_code) and any(origin_code in h.doc_codes for h in hits)
    return KnowledgeResult(
        query_text=text[:500],
        query_codes=codes,
        hits=hits,
        relevant=code_match or top_cos >= ctx.settings.rag_relevance_threshold,
        top_cosine=top_cos,
        origin_code=origin_code,
        origin_code_known=known,
    )
