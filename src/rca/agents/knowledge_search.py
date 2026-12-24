"""Knowledge Search agent: find the known issues, postmortems and runbooks that match.

The query is built in code (reproducible, costs no quota): the origin service and its error
codes first, then the other non-benign codes, what a suspected change changed, and the ticket
title. When the origin gives no message of its own (unknown, or an outside service with no
logs), the plain-language warnings of the services that failed take its place. "Relevant"
means an exact error-code match, or a top cosine at or above tau.
The expanded second search counts only an exact code match: the words it adds can lift a
document over tau without any new evidence.
"""

from typing import NamedTuple

from rca.agents.context import FALLBACK_ERRORS, AgentContext
from rca.agents.fallback import best_hit
from rca.agents.log_analysis import digest
from rca.agents.prompts import load_prompt
from rca.schemas.findings import CorrelationReport, ErrorCluster, LogFindings
from rca.schemas.incident import IncidentInput
from rca.schemas.knowledge import ChangeCandidate, ChangeReport, KbHit, KnowledgeResult
from rca.schemas.llm import QueryRewriteLLM
from rca.security.guards import QUARANTINE, quarantine_text, untrusted
from rca.taxonomy import SERVICES, ServiceId, blamed_dependency
from rca.tools.kb_tools import KbDocView

AGENT = "knowledge_search"
MAX_CODES = 6
MAX_PLAIN_MESSAGES = 2
QUERY_LIMIT = 500  # characters
MAX_RESOLUTION_CHARS = 4_000  # keeps the report prompt well under LLM_MAX_INPUT_TOKENS


class SearchQuery(NamedTuple):
    """The search text, the error codes for the exact-match boost, and the origin's code."""

    text: str
    codes: list[str]
    origin_code: str | None  # the origin's main error code, if it has one


def build_query(
    incident: IncidentInput,
    findings: LogFindings,
    correlation: CorrelationReport,
    change: ChangeReport | None = None,
) -> SearchQuery:
    """Build the knowledge-base query in code from codes, the origin and the ticket title."""
    origin = correlation.origin_service
    origin_clusters = [cluster for cluster in findings.clusters if cluster.service == origin]
    origin_code = _origin_code(origin, origin_clusters, findings)

    codes: list[str] = []
    candidates = [
        origin_code,
        *(entry.signal for entry in correlation.timeline),
        *(cluster.error_code for cluster in findings.clusters),
    ]
    for code in candidates:
        is_error_code = code is not None and "-" in code  # timeline signals may be "latency"
        if is_error_code and code not in codes:
            codes.append(code)
    codes = codes[:MAX_CODES]

    failed = {entry.service for entry in correlation.timeline}
    words = [origin.value if origin else ""]
    if origin_clusters:  # prefer the message behind the origin's code over, say, a retry note
        sample = next(
            (cluster for cluster in origin_clusters if cluster.error_code == origin_code),
            origin_clusters[0],
        )
        words.append(quarantine_text(sample.sample_message)[0][:160])
    else:
        words += _plain_messages(findings, failed)
    suspect = _suspect_change(change, failed)
    if suspect:
        # What changed ("tls_inspection: off -> on") finds a document; the type alone rarely does.
        words.append(f"after {quarantine_text(suspect.summary)[0][:120]}")
    words.append(incident.title)
    text = " ".join([*codes, *[word for word in words if word]])
    return SearchQuery(text=text, codes=codes, origin_code=origin_code)


def _plain_messages(findings: LogFindings, failed: set[ServiceId]) -> list[str]:
    """Up to two code-less warnings or errors from services that failed or look suspect.

    Edge services are left out: they log client retry notes, which say nothing about the cause.
    """
    services = failed | set(findings.suspected_services)
    plain = [
        cluster
        for cluster in findings.clusters
        if cluster.error_code is None
        and cluster.service in services
        and SERVICES[cluster.service].tier != "edge"
        and cluster.sample_message != QUARANTINE
    ]
    return [quarantine_text(c.sample_message)[0][:120] for c in plain[:MAX_PLAIN_MESSAGES]]


def _suspect_change(change: ChangeReport | None, failed: set[ServiceId]) -> ChangeCandidate | None:
    """The change worth searching for: on the origin, or on a service that itself failed."""
    if change is None:
        return None
    return next(
        (c for c in change.candidates if c.relevance == "high" or c.service in failed), None
    )


def _origin_code(
    origin: ServiceId | None, origin_clusters: list[ErrorCluster], findings: LogFindings
) -> str | None:
    """The error code that best represents the origin.

    Usually the origin's own first coded error. An origin that cannot log (the external payment
    provider) has none, so we take the code another service uses to blame it (PAY-5041).
    """
    own_code = next((cluster.error_code for cluster in origin_clusters if cluster.error_code), None)
    if own_code is not None or origin is None:
        return own_code
    return next(
        (
            cluster.error_code
            for cluster in findings.clusters
            if blamed_dependency(cluster.error_code) == origin
        ),
        None,
    )


def run(
    incident: IncidentInput,
    findings: LogFindings,
    correlation: CorrelationReport,
    ctx: AgentContext,
    change: ChangeReport | None = None,
    query_override: str | None = None,
) -> KnowledgeResult:
    """Search the knowledge base and decide whether the best hits are relevant."""
    query = build_query(incident, findings, correlation, change)
    text = (query_override or query.text)[:QUERY_LIMIT]
    hits: list[KbHit] = ctx.tools.call(
        AGENT, "search_kb", {"query": text, "codes": query.codes}, ctx.step_id
    )
    top_cosine = max((hit.cosine for hit in hits), default=0.0)
    any_code_match = any(hit.code_match for hit in hits)
    # An expanded query carries words the code or the model added (neighbours, synonyms), which
    # can lift a document over tau on their own: there, only an exact code match is evidence.
    relevant_by_cosine = (
        query_override is None and top_cosine >= ctx.settings.rag_relevance_threshold
    )
    origin_code_known = bool(query.origin_code) and any(
        query.origin_code in hit.doc_codes for hit in hits
    )
    result = KnowledgeResult(
        query_text=text,
        query_codes=query.codes,
        hits=hits,
        relevant=any_code_match or relevant_by_cosine,
        top_cosine=top_cosine,
        origin_code=query.origin_code,
        origin_code_known=origin_code_known,
    )
    return result.model_copy(update={"resolution": _resolution(result, ctx)})


def _resolution(knowledge: KnowledgeResult, ctx: AgentContext) -> KbHit | None:
    """The best document's whole Resolution, unless the search already returned all of it.

    Search ranks chunks by how well they match the symptoms, so a document's Resolution section
    rarely makes the top five; without it the solution writes fix steps from general knowledge.
    """
    best = best_hit(knowledge)
    if best is None:
        return None
    outcome = ctx.tools.try_call(AGENT, "get_kb_doc", {"doc_id": best.doc_id}, ctx.step_id)
    if not outcome.ok:  # the extra context is optional; the search result stands
        ctx.notes.append(f"resolution lookup skipped: {outcome.error}")
        return None
    doc: KbDocView | None = outcome.result
    chunk_id = doc.section_chunks.get("Resolution") if doc else None
    if doc is None or chunk_id is None:
        return None
    content = f"Resolution: {doc.sections['Resolution']}"
    if any(hit.chunk_id == chunk_id and content in hit.content for hit in knowledge.hits):
        return None
    if len(content) > MAX_RESOLUTION_CHARS:
        content = f"{content[:MAX_RESOLUTION_CHARS]} (cut here: the document has more)"
    return best.model_copy(update={"chunk_id": chunk_id, "content": content})


def expand(
    incident: IncidentInput,
    findings: LogFindings,
    correlation: CorrelationReport,
    previous: KnowledgeResult,
    ctx: AgentContext,
    change: ChangeReport | None = None,
) -> KnowledgeResult:
    """Second search: an LLM rewrite of the query if affordable, else neighbours + synonyms."""
    query = build_query(incident, findings, correlation, change)
    rewritten = _rewrite_with_llm(query.text, findings, ctx) if ctx.can_call() else None
    if rewritten is None:  # deterministic expansion: the origin's dependencies and synonyms
        origin = correlation.origin_service
        neighbours = [dep.value for dep in SERVICES[origin].depends_on] if origin else []
        rewritten = " ".join([query.text, *neighbours, "timeout failure degraded errors outage"])
    result = run(incident, findings, correlation, ctx, change, query_override=rewritten)
    return result.model_copy(update={"attempts": previous.attempts + 1})


def _rewrite_with_llm(query_text: str, findings: LogFindings, ctx: AgentContext) -> str | None:
    """Ask the model for a better query; None if it can't be afforded or fails."""
    prompt = load_prompt("expand_search")
    try:
        result = ctx.llm(
            "expand_search",
            task="expand_search.rewrite",
            system=prompt.system,
            user_parts=[
                untrusted("query", query_text),
                untrusted("log_digest", digest(findings)),
                "Task: return a better search query.",
            ],
            schema=QueryRewriteLLM,
            thinking="low",
            prompt_version=prompt.version,
        )
    except FALLBACK_ERRORS as exc:
        ctx.notes.append(f"query rewrite skipped: {type(exc).__name__}")
        return None
    return result.data.query.strip()[:QUERY_LIMIT] or None
