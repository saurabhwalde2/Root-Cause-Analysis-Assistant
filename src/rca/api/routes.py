"""HTTP routes. Thin: validate, call the service, return JSON."""

import uuid
from typing import Literal

import psycopg
from fastapi import APIRouter, Path, Query, Request, Response
from fastapi.responses import JSONResponse
from psycopg_pool import PoolTimeout

from rca.schemas.api import (
    AnalyzeRequest,
    IncidentCreate,
    KbDraftCreate,
    KbDraftDecision,
    ReviewRequest,
    StatusChange,
)
from rca.schemas.records import INCIDENT_ID_PATTERN
from rca.schemas.state import HumanReview
from rca.services.rca_service import NotFound, RCAService

router = APIRouter()
# Largest page of incidents one request returns. The default is the largest page, so a client
# that sends no paging parameters gets the same list as before while it fits.
PAGE_MAX = 500
PageLimit = Query(PAGE_MAX, ge=1, le=PAGE_MAX)
PageOffset = Query(0, ge=0)
IncidentId = Path(pattern=INCIDENT_ID_PATTERN)


def _service(request: Request) -> RCAService:
    """The service built at startup."""
    return request.app.state.service


def _run_id(value: str) -> str:
    """The run ID in canonical UUID form; anything else is a 404, not a 500."""
    try:
        return str(uuid.UUID(value))
    except ValueError:
        raise NotFound(f"run {value[:40]} not found") from None


@router.get("/health")
def health(request: Request) -> JSONResponse:
    """200 when the database answers, 503 when it doesn't; says whether the LLM is on."""
    service = _service(request)
    try:
        service.deps.repo.ping()
        db_ok = True
    except (psycopg.Error, PoolTimeout):
        db_ok = False
    body = {
        "status": "ok" if db_ok else "degraded",
        "db": db_ok,
        "llm": service.deps.gateway is not None,
    }
    return JSONResponse(body, status_code=200 if db_ok else 503)


@router.get("/incidents")
def list_incidents(
    request: Request, response: Response, limit: int = PageLimit, offset: int = PageOffset
) -> list[dict]:
    """A page of incidents, oldest first; the X-Total-Count header gives the full count."""
    service = _service(request)
    response.headers["X-Total-Count"] = str(service.count_incidents())
    return service.list_incidents(limit, offset)


@router.get("/dashboard")
def dashboard(
    request: Request,
    bucket: Literal["hour", "day"] = "day",
    limit: int = PageLimit,
    offset: int = PageOffset,
) -> dict:
    """Counts by status and severity level and a trend over every incident; a page of rows."""
    return _service(request).dashboard(bucket, limit, offset)


@router.post("/incidents", status_code=201)
def create_incident(body: IncidentCreate, request: Request) -> dict:
    """Store a custom incident (its text is masked first)."""
    return _service(request).create_incident(body.model_dump(mode="json"))


@router.get("/incidents/{incident_id}/history")
def incident_history(request: Request, incident_id: str = IncidentId) -> dict:
    """The incident's status (open, in_progress, resolved), its version and every change."""
    return _service(request).incident_status(incident_id)


@router.post("/incidents/{incident_id}/status")
def change_incident_status(
    body: StatusChange, request: Request, incident_id: str = IncidentId
) -> dict:
    """An engineer moves the incident to a new status; returns the status and history."""
    return _service(request).change_status(incident_id, body)


@router.post("/incidents/{incident_id}/kb-drafts", status_code=201)
def create_kb_draft(body: KbDraftCreate, request: Request, incident_id: str = IncidentId) -> dict:
    """Save a fixed incident as a known-problem draft; a person approves it before publishing."""
    return _service(request).create_kb_draft(incident_id, body)


@router.get("/kb-drafts")
def list_kb_drafts(
    request: Request,
    status: Literal["draft", "approved", "rejected", "published"] | None = None,
) -> list[dict]:
    """Known-problem drafts, newest first (at most 100), optionally only one status."""
    return _service(request).list_kb_drafts(status)


@router.post("/kb-drafts/{draft_id}/decision")
def decide_kb_draft(
    body: KbDraftDecision, request: Request, draft_id: int = Path(ge=1, le=2**62)
) -> dict:
    """Approve a waiting draft for publishing, or reject it."""
    return _service(request).decide_kb_draft(draft_id, body)


@router.post("/analyze", status_code=202)
def analyze(body: AnalyzeRequest, request: Request) -> dict:
    """Start an analysis in the background and return its run ID (202)."""
    run_id = _service(request).start_run(body.incident_id)
    return {"run_id": run_id, "status": "running"}


@router.get("/runs/{run_id}")
def get_run(run_id: str, request: Request) -> dict:
    """A run with its steps, report, reviews and pending review reasons."""
    return _service(request).get_run(_run_id(run_id))


@router.get("/runs/{run_id}/evidence")
def evidence(run_id: str, request: Request) -> list[dict]:
    """The log lines the report cites, for display as plain text."""
    service = _service(request)
    return service.evidence_lines(service.get_run(_run_id(run_id)))


@router.post("/runs/{run_id}/review")
def review(run_id: str, body: ReviewRequest, request: Request) -> dict:
    """Approve, correct or reject a run's report."""
    decision = HumanReview(**body.model_dump(exclude={"reviews_seen"}))
    return _service(request).review(_run_id(run_id), decision, body.reviews_seen)


@router.get("/quota")
def quota(request: Request) -> dict:
    """Model requests used and left today, and when the quota resets."""
    return _service(request).quota()
