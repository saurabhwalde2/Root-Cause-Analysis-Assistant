"""HTTP routes. Thin: validate, call the service, return JSON."""

import uuid

import psycopg
from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse
from psycopg_pool import PoolTimeout

from rca.schemas.api import AnalyzeRequest, IncidentCreate, ReviewRequest
from rca.schemas.state import HumanReview
from rca.services.rca_service import NotFound, RCAService

router = APIRouter()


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
def list_incidents(request: Request) -> list[dict]:
    """Every stored incident, oldest first."""
    return _service(request).list_incidents()


@router.post("/incidents", status_code=201)
def create_incident(body: IncidentCreate, request: Request) -> dict:
    """Store a custom incident (its text is masked first)."""
    return _service(request).create_incident(body.model_dump(mode="json"))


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
    decision = HumanReview(**body.model_dump(), reviewer="local-user")
    return _service(request).review(_run_id(run_id), decision)


@router.get("/quota")
def quota(request: Request) -> dict:
    """Model requests used and left today, and when the quota resets."""
    return _service(request).quota()
