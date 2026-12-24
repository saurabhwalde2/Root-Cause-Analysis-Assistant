"""The known-problem draft for an incident that a solution from the web fixed."""

import re

from rca.schemas.api import KbDraftCreate
from rca.schemas.web import WebStep
from rca.taxonomy import UNLISTED, active_services

MAX_SYMPTOMS = 1000
MAX_FIX = 2000
MAX_CHECK = 500
_ERROR_CODE = re.compile(r"[A-Z]{2,6}-\d{4}")


def draft_from_web(incident: dict, run: dict, history: list[dict]) -> KbDraftCreate:
    """The draft: the ticket's symptoms, the web cause and steps, and how the fix was confirmed.

    `run` holds an accepted suggestion and `history` is the incident's status changes. The type
    of problem stays empty for a person to judge, because the report did not know the cause.
    """
    web = run["web_suggestion"]
    fixed: dict = next(
        (event for event in reversed(history) if event["to_status"] == "resolved"), {}
    )
    confirmed = fixed.get("verified_check") or fixed.get("comment") or ""
    corrections = [review.get("corrected_origin") for review in run.get("reviews", [])]
    origin = next(
        (service for service in reversed(corrections) if service),
        (run.get("report") or {}).get("origin_service"),
    )
    return KbDraftCreate(
        title=incident["title"],
        symptoms=incident["symptom"][:MAX_SYMPTOMS],
        cause=web["cause"] or "The web pages did not name a cause.",
        fix=_fix([WebStep.model_validate(step) for step in web["steps"]]),
        verification=confirmed[:MAX_CHECK] or None,
        origin_service=origin if origin in active_services() and origin != UNLISTED else None,
        error_codes=_codes(run),
    )


def _fix(steps: list[WebStep]) -> str:
    """One line per step with how to do and check it, or the actions alone if that is too long."""
    lines = []
    for step in steps:
        line = f"{_sentence(step.action)}."
        if step.how:
            line += f" How: {_sentence(step.how)}."
        if step.check:
            line += f" Check: {_sentence(step.check)}."
        lines.append(line)
    full = "\n".join(lines)
    return full if len(full) <= MAX_FIX else "\n".join(_sentence(step.action) for step in steps)


def _sentence(text: str) -> str:
    """`text` on one line, without its full stop."""
    return " ".join(text.split()).rstrip(" .;")


def _codes(run: dict) -> list[str]:
    """The error codes the run searched the knowledge base with."""
    for step in run.get("steps", []):
        knowledge = (step.get("output") or {}).get("knowledge")
        if knowledge:
            codes = knowledge.get("query_codes", [])
            return [code for code in codes if _ERROR_CODE.fullmatch(code)][:5]
    return []
