"""HTTP routes. Thin: validate, call the service, return JSON."""

import uuid

import psycopg
from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse

from rca.schemas.api import AnalyzeRequest, IncidentCreate, ReviewRequest
from rca.schemas.state import HumanReview
from rca.services.rca_service import NotFound, RCAService

router = APIRouter()


def _svc(request: Request) -> RCAService:
    return request.app.state.service


def _run_id(value: str) -> str:
    try:
        return str(uuid.UUID(value))
    except ValueError:
        raise NotFound(f"run {value[:40]} not found") from None


@router.get("/health")
def health(request: Request) -> JSONResponse:
    svc = _svc(request)
    try:
        svc.deps.repo.requests_today(svc.deps.settings.llm_model_default)
        db = True
    except psycopg.Error:
        db = False
    body = {"status": "ok" if db else "degraded", "db": db, "llm": svc.deps.gateway is not None}
    return JSONResponse(body, status_code=200 if db else 503)


@router.get("/incidents")
def list_incidents(request: Request) -> list[dict]:
    return _svc(request).list_incidents()


@router.post("/incidents", status_code=201)
def create_incident(body: IncidentCreate, request: Request) -> dict:
    return _svc(request).create_incident(body.model_dump(mode="json"))


@router.post("/analyze", status_code=202)
def analyze(body: AnalyzeRequest, request: Request) -> dict:
    run_id = _svc(request).start_run(body.incident_id)
    return {"run_id": run_id, "status": "running"}


@router.get("/runs/{run_id}")
def get_run(run_id: str, request: Request) -> dict:
    return _svc(request).get_run(_run_id(run_id))


@router.get("/runs/{run_id}/evidence")
def evidence(run_id: str, request: Request) -> list[dict]:
    svc = _svc(request)
    return svc.evidence_lines(svc.get_run(_run_id(run_id)))


@router.post("/runs/{run_id}/review")
def review(run_id: str, body: ReviewRequest, request: Request) -> dict:
    decision = HumanReview(**body.model_dump(), reviewer="local-user")
    return _svc(request).review(_run_id(run_id), decision)


@router.get("/quota")
def quota(request: Request) -> dict:
    return _svc(request).quota()
