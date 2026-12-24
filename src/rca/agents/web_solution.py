"""Web Solution agent: what does the web say about a problem nobody here has documented?

The search words are chosen and cleaned in code, because they leave the company: Tavily may keep
them. The model then writes a suggestion from the extracts, and code drops every step whose page
was not among them. The result is shown beside the report and never becomes part of it.
"""

import re

from rca.agents.context import FALLBACK_ERRORS, AgentContext
from rca.agents.prompts import load_prompt
from rca.errors import WebSearchError
from rca.privacy.masking import PLACEHOLDER, mask_text
from rca.schemas.findings import CorrelationReport, LogFindings
from rca.schemas.incident import IncidentInput
from rca.schemas.knowledge import KnowledgeResult
from rca.schemas.llm import WebSolutionLLM
from rca.schemas.web import MAX_WEB_STEPS, WebPage, WebSource, WebStep, WebSuggestion
from rca.security.guards import QUARANTINE, quarantine_text, untrusted
from rca.taxonomy import SERVICES, is_benign

AGENT = "web_solution"
MAX_QUERY = 300  # characters
MIN_WORDS = 3
NO_ANSWER = "the web search did not answer"
NO_SUGGESTION = "the AI model could not turn the pages into a suggestion"

_SYSTEMS = "|".join(re.escape(name.value) for name in sorted(SERVICES, key=len, reverse=True))
# What only this company knows. Losing a useful word is better than sending a private one.
_PRIVATE = [
    PLACEHOLDER,
    re.compile(r"\[[^\]]*\]"),  # "[time assumed]" and other marks the app added
    re.compile(r"\b\w+://\S+"),
    re.compile(r"\S*\\\S*"),  # Windows paths and DOMAIN\user
    re.compile(r"(?<!\w)~?/(?:[^\s/]+/)+[^\s/]*"),  # paths, which can hold user and project names
    re.compile(rf"(?i)(?<![\w-])(?:{_SYSTEMS})(?![\w-])"),
    # Host names. A class name (java.net.SocketTimeoutException) ends in a capitalised word, stays.
    re.compile(r"\b(?:[A-Za-z0-9_-]+\.)+(?:[a-z]{2,}|[A-Z]{2,})\b(?!\.?\w)"),
    re.compile(r"\b\d{1,3}(?:\.\d{1,3}){3}(?::\d+)?\b"),
    # Internal codes, tickets, dates, UUIDs and numbered hosts: words with a hyphen and a digit.
    re.compile(r"\b(?=[\w-]*\d)\w+(?:-\w+)+\b"),
    re.compile(r"\b[A-Za-z]{2,}\d{2,}\b"),  # web01
    re.compile(r"\b(?=\w*\d)\w{8,}\b|\b\d{5,}\b"),  # long IDs
]


def clean_words(text: str, secret: bytes) -> str:
    """`text` as it may leave the company, cut to MAX_QUERY; empty if too little is left."""
    text = quarantine_text(text)[0].replace(QUARANTINE, " ")
    text = mask_text(text, secret)[0]
    for private in _PRIVATE:
        text = private.sub(" ", text)
    text = re.sub(r"[*`#<>|{}\"]+", " ", text)
    text = re.sub(r"\s+([,.;:!?])", r"\1", " ".join(text.split())).strip(" ,.;:-")
    if len(text) > MAX_QUERY:
        text = text[:MAX_QUERY].rsplit(" ", 1)[0]
    return text if len(re.findall(r"[^\W\d_]{2,}", text)) >= MIN_WORDS else ""


def search_words(
    incident: IncidentInput,
    findings: LogFindings,
    correlation: CorrelationReport,
    knowledge: KnowledgeResult,
    secret: bytes,
) -> str:
    """The words to search for: the error message closest to the cause, else the ticket's text."""
    origin, code = correlation.origin_service, knowledge.origin_code
    failures = [
        cluster
        for cluster in findings.clusters
        if cluster.error_code is None or not is_benign(cluster.error_code)
    ]
    # False sorts first: the starting error, then the starting system, then coded errors.
    failures.sort(
        key=lambda cluster: (
            code is None or cluster.error_code != code,
            origin is None or cluster.service != origin,
            cluster.error_code is None,
        )
    )
    for cluster in failures:
        words = clean_words(cluster.sample_message, secret)
        if words:
            return words
    return clean_words(f"{incident.title}. {incident.symptom or ''}", secret)


def run(
    incident: IncidentInput,
    findings: LogFindings,
    correlation: CorrelationReport,
    knowledge: KnowledgeResult,
    ctx: AgentContext,
) -> WebSuggestion:
    """Search the web and suggest a solution; a failure is an outcome, never an exception."""
    secret = ctx.settings.require("pseudonym_secret").encode()
    query = search_words(incident, findings, correlation, knowledge, secret)
    if not query or ctx.web is None:
        return WebSuggestion(outcome="nothing_useful")
    try:
        pages = ctx.web.search(query)
    except WebSearchError as exc:
        ctx.notes.append(f"web search failed: {exc}")
        return WebSuggestion(outcome="failed", query=query, problem=NO_ANSWER)
    if not pages:
        return WebSuggestion(outcome="nothing_useful", query=query)
    prompt = load_prompt(AGENT)
    try:
        answer = ctx.llm(
            AGENT,
            task=f"{AGENT}.suggest",
            system=prompt.system,
            user_parts=_prompt_parts(incident, query, pages),
            schema=WebSolutionLLM,
            thinking="low",
            prompt_version=prompt.version,
        ).data
    except FALLBACK_ERRORS as exc:
        ctx.notes.append(f"no suggestion written: {type(exc).__name__}")
        return WebSuggestion(outcome="failed", query=query, problem=NO_SUGGESTION)
    return _checked(answer, pages, query)


def _prompt_parts(incident: IncidentInput, query: str, pages: list[WebPage]) -> list[str]:
    """The ticket, the search words and the numbered pages, each marked as untrusted."""
    return [
        untrusted("incident", f"Title: {incident.title}\nSymptom: {incident.symptom or ''}"),
        untrusted("search_words", query),
        *(
            untrusted("web_page", f"Page {number}: {page.title}\n{page.content}")
            for number, page in enumerate(pages, start=1)
        ),
    ]


def _checked(answer: WebSolutionLLM, pages: list[WebPage], query: str) -> WebSuggestion:
    """The answer within its bounds, without the steps that name no page we showed."""
    steps = [
        WebStep(
            action=step.action.strip()[:300],
            risk=step.risk,
            how=step.how.strip()[:400],
            check=step.check.strip()[:300],
            source=step.source,
        )
        for step in answer.steps
        if 1 <= step.source <= len(pages) and step.action.strip()
    ][:MAX_WEB_STEPS]
    if not answer.useful or not steps:
        return WebSuggestion(outcome="nothing_useful", query=query)
    sources = [
        WebSource(number=number, title=pages[number - 1].title, url=pages[number - 1].url)
        for number in sorted({step.source for step in steps})
    ]
    return WebSuggestion(
        outcome="suggested",
        query=query,
        cause=answer.cause.strip()[:600],
        steps=steps,
        sources=sources,
    )
