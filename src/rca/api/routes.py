"""HTTP routes. Thin: check who is asking, validate, call the service, return JSON.

A route on `router` needs a session; only those on `public` do not. A route about one incident
or run takes it through `OwnIncident` or `OwnRun`, which answer 404 when the person may not see it.
"""

import uuid
from typing import Annotated, Literal

import psycopg
from fastapi import APIRouter, Depends, Path, Query, Request, Response
from fastapi.responses import JSONResponse
from psycopg_pool import PoolTimeout

from rca.schemas.api import (
    AnalyzeRequest,
    Assignment,
    Credentials,
    IncidentCreate,
    KbDocumentCreate,
    KbDraftCreate,
    KbDraftDecision,
    PasswordChange,
    PastedText,
    Registration,
    ReviewRequest,
    StatusChange,
    UserChange,
    Username,
    WebDecision,
)
from rca.schemas.records import INCIDENT_ID_PATTERN
from rca.schemas.state import HumanReview
from rca.schemas.tools import KB_DOC_ID_PATTERN
from rca.services.accounts import SESSION_HOURS, Accounts, NotAllowed, User
from rca.services.rca_service import NotFound, RCAService

# Largest page of incidents one request returns. The default is the largest page, so a client
# that sends no paging parameters gets the same list as before while it fits.
PAGE_MAX = 500
PageLimit = Query(PAGE_MAX, ge=1, le=PAGE_MAX)
PageOffset = Query(0, ge=0, le=2**62)  # PostgreSQL refuses an offset over 2**63


def _service(request: Request) -> RCAService:
    """The service built at startup."""
    return request.app.state.service


def _run_id(value: str) -> str:
    """The run ID in canonical UUID form; anything else is a 404, not a 500."""
    try:
        return str(uuid.UUID(value))
    except ValueError:
        raise NotFound(f"run {value[:40]} not found") from None


class TooManyRequests(Exception):
    """A person or the sign-in page is past its limit; `wait_s` says when to try again."""

    def __init__(self, wait_s: int) -> None:
        """Keep the wait in seconds."""
        super().__init__(f"too many requests; try again in {wait_s} s")
        self.wait_s = wait_s


def _accounts(request: Request) -> Accounts:
    """The accounts service built at startup."""
    return request.app.state.accounts


def _token(request: Request) -> str:
    """The session token of an `Authorization: Bearer` header, or an empty string."""
    scheme, _, token = request.headers.get("authorization", "").partition(" ")
    return token.strip() if scheme.lower() == "bearer" else ""


def current_user(request: Request) -> User:
    """Whoever is signed in; a POST other than signing out counts against their limit."""
    user = _accounts(request).user_for(_token(request))
    if request.method == "POST" and request.url.path != "/sign-out":
        wait_s = request.app.state.post_limiter.wait_s(user.username)
        if wait_s:
            raise TooManyRequests(wait_s)
    return user


SignedIn = Annotated[User, Depends(current_user)]


def current_lead(user: SignedIn) -> User:
    """Whoever is signed in, if they are a lead."""
    if not user.is_lead:
        raise NotAllowed("only a lead can do this")
    return user


Lead = Annotated[User, Depends(current_lead)]


def _check_visible(request: Request, user: User, incident_id: str) -> str:
    """The incident's ID, if this person may see it; the same 404 as for an unknown one if not."""
    if not user.is_lead:
        incident = _service(request).get_incident(incident_id)
        if user.username not in (incident["created_by"], incident["assigned_to"]):
            raise NotFound(f"incident {incident_id} not found")
    return incident_id


def own_incident(
    request: Request, user: SignedIn, incident_id: str = Path(pattern=INCIDENT_ID_PATTERN)
) -> str:
    """The incident in the address, if this person may see it."""
    return _check_visible(request, user, incident_id)


def own_run(request: Request, user: SignedIn, run_id: str) -> str:
    """The run in the address, if this person may see its incident."""
    run_id = _run_id(run_id)
    if not user.is_lead:
        try:
            _check_visible(request, user, _service(request).run_incident(run_id))
        except NotFound:
            raise NotFound(f"run {run_id} not found") from None
    return run_id


OwnIncident = Annotated[str, Depends(own_incident)]
OwnRun = Annotated[str, Depends(own_run)]

public = APIRouter()
router = APIRouter(dependencies=[Depends(current_user)])


def _limit_sign_ins(request: Request, who: str) -> None:
    """Refuse a sign-in or registration past the limit for this name or for everyone together.

    A name past its limit does not use up the shared one, or one caller could keep everyone out.
    A name is counted only once the shared limit allows it, so made-up names do not pile up.
    """
    by_name, together = request.app.state.sign_ins, request.app.state.all_sign_ins
    wait_s = by_name.wait_s(who, count=False) or together.wait_s("all") or by_name.wait_s(who)
    if wait_s:
        raise TooManyRequests(wait_s)


@public.post("/register", status_code=201)
def register(body: Registration, request: Request) -> dict:
    """Create a member account; it sees nothing until it adds or is assigned an incident."""
    _limit_sign_ins(request, body.username)
    return _accounts(request).register(body.username, body.password.get_secret_value())


@public.post("/sign-in")
def sign_in(body: Credentials, request: Request) -> dict:
    """Start a session; its token goes in the Authorization header of every other request."""
    _limit_sign_ins(request, body.username)
    token = _accounts(request).sign_in(body.username, body.password.get_secret_value())
    return {"token": token, "expires_in_s": SESSION_HOURS * 3600}


@router.post("/sign-out", status_code=204)
def sign_out(request: Request) -> None:
    """End this session."""
    _accounts(request).sign_out(_token(request))


@router.get("/me")
def me(request: Request, user: SignedIn) -> dict:
    """The signed-in person's username and role, and the incidents newly assigned to them."""
    new = _service(request).new_assignments(user.username)
    return {"username": user.username, "role": user.role, "new_assignments": new}


@router.post("/me/password", status_code=204)
def change_password(body: PasswordChange, request: Request, user: SignedIn) -> None:
    """Change your own password; every other session of yours ends."""
    _limit_sign_ins(request, user.username)  # or a stolen session could guess the password
    current, new = (p.get_secret_value() for p in (body.current_password, body.new_password))
    _accounts(request).change_password(user.username, _token(request), current, new)


@router.get("/users")
def list_users(request: Request, user: SignedIn) -> list[dict]:
    """Every account for a lead; a member gets only the names an incident can be assigned to."""
    users = _accounts(request).list_users()
    if user.is_lead:
        return users
    return [{"username": u["username"], "active": True} for u in users if u["active"]]


@router.post("/users/{username}")
def change_user(username: Username, body: UserChange, request: Request, lead: Lead) -> dict:
    """Change an account's role, or switch it on or off."""
    return _accounts(request).change_user(username, body.role, body.active, lead.username)


@public.get("/health")
def health(request: Request) -> JSONResponse:
    """200, or 503 if the database is down or another API has it; says whether the LLM is on."""
    service = _service(request)
    only_api = False
    try:
        service.deps.repo.ping()
        db_ok = True
        only_api = service.claim is None or service.claim.held()
    except (psycopg.Error, PoolTimeout):
        db_ok = False
    body = {
        "status": "ok" if only_api else "degraded",
        "db": db_ok,
        "llm": service.deps.gateway is not None,
    }
    return JSONResponse(body, status_code=200 if only_api else 503)


@router.get("/incidents")
def list_incidents(
    request: Request,
    response: Response,
    user: SignedIn,
    limit: int = PageLimit,
    offset: int = PageOffset,
    assigned_to_me: bool = False,
    newest_first: bool = False,
) -> list[dict]:
    """A page of the person's incidents; X-Total-Count gives the full count.

    Oldest first unless `newest_first`.
    """
    service = _service(request)
    assigned_to = user.username if assigned_to_me else None
    response.headers["X-Total-Count"] = str(service.count_incidents(user.viewer, assigned_to))
    return service.list_incidents(limit, offset, user.viewer, assigned_to, newest_first)


@router.get("/dashboard")
def dashboard(
    request: Request,
    user: SignedIn,
    bucket: Literal["hour", "day"] = "day",
    limit: int = PageLimit,
    offset: int = PageOffset,
    newest_first: bool = False,
) -> dict:
    """Counts by status and severity level and a trend, over the person's incidents."""
    return _service(request).dashboard(bucket, limit, offset, newest_first, user.viewer)


@router.post("/incidents", status_code=201)
def create_incident(body: IncidentCreate, request: Request, user: SignedIn) -> dict:
    """Store a custom incident (its text is masked first)."""
    return _service(request).create_incident(body.model_dump(mode="json"), user.username)


@router.get("/incidents/{incident_id}")
def get_incident(request: Request, incident_id: OwnIncident) -> dict:
    """One incident: the fields of GET /incidents, its status version and its pasted logs."""
    service = _service(request)
    pasted = service.deps.repo.pasted_logs(incident_id)
    return {**service.get_incident(incident_id), "pasted_logs": pasted}


@router.post("/incidents/{incident_id}/logs")
def add_logs(body: PastedText, request: Request, user: SignedIn, incident_id: OwnIncident) -> dict:
    """How pasted log text is read, masked; with `save` it is also stored for this incident."""
    return _service(request).add_logs(incident_id, body, user.username)


@router.delete("/incidents/{incident_id}/logs/{paste_id}", status_code=204)
def remove_logs(
    request: Request,
    user: SignedIn,
    incident_id: OwnIncident,
    paste_id: int = Path(ge=1, le=2**62),
) -> None:
    """Leave a paste out of later analyses; reports already made keep their evidence."""
    _service(request).remove_logs(incident_id, paste_id, user.username)


@router.post("/incidents/{incident_id}/assign")
def assign(body: Assignment, request: Request, user: SignedIn, incident_id: OwnIncident) -> dict:
    """Give an incident you may see to an account, or to nobody; returns the incident."""
    return _service(request).assign(incident_id, body.assigned_to, user.username)


@router.post("/incidents/{incident_id}/seen", status_code=204)
def mark_seen(request: Request, user: SignedIn, incident_id: OwnIncident) -> None:
    """The person opened an incident assigned to them; it is no longer listed as new."""
    _service(request).mark_assignment_seen(incident_id, user.username)


@router.get("/incidents/{incident_id}/latest-run")
def latest_run(request: Request, incident_id: OwnIncident) -> dict:
    """The incident's latest run, as GET /runs/{id} returns it; `run` is null if it has none."""
    return {"run": _service(request).latest_run(incident_id)}


@router.get("/incidents/{incident_id}/history")
def incident_history(request: Request, incident_id: OwnIncident) -> dict:
    """The incident's status (open, in_progress, resolved), its version and every change."""
    return _service(request).incident_status(incident_id)


@router.post("/incidents/{incident_id}/status")
def change_incident_status(
    body: StatusChange, request: Request, user: SignedIn, incident_id: OwnIncident
) -> dict:
    """An engineer moves the incident to a new status; returns the status and history."""
    return _service(request).change_status(incident_id, body, user.username)


@router.post("/incidents/{incident_id}/kb-drafts", status_code=201)
def create_kb_draft(
    body: KbDraftCreate, request: Request, user: SignedIn, incident_id: OwnIncident
) -> dict:
    """Save a fixed incident as a known-problem draft; a person approves it before publishing."""
    return _service(request).create_kb_draft(incident_id, body, user.username)


@router.get("/kb-drafts")
def list_kb_drafts(
    request: Request,
    response: Response,
    user: SignedIn,
    status: Literal["draft", "approved", "rejected", "published", "withdrawn"] | None = None,
    incident_id: str | None = Query(None, pattern=INCIDENT_ID_PATTERN),
    limit: int = Query(100, ge=1, le=100),
    offset: int = PageOffset,
) -> list[dict]:
    """A page of known-problem drafts, newest first; X-Total-Count gives the full count."""
    service = _service(request)
    total = service.count_kb_drafts(status, user.viewer, incident_id)
    response.headers["X-Total-Count"] = str(total)
    return service.list_kb_drafts(status, user.viewer, limit, offset, incident_id)


@router.get("/kb-documents")
def list_kb_documents(
    request: Request,
    response: Response,
    text: str | None = Query(None, max_length=100),
    limit: int = Query(25, ge=1, le=100),
    offset: int = PageOffset,
) -> list[dict]:
    """A page of the knowledge base, by document ID; X-Total-Count gives the full count."""
    service = _service(request)
    response.headers["X-Total-Count"] = str(service.count_kb_documents(text))
    return service.list_kb_documents(text, limit, offset)


@router.get("/kb-documents/{doc_id}")
def get_kb_document(request: Request, doc_id: str = Path(pattern=KB_DOC_ID_PATTERN)) -> dict:
    """One knowledge-base document with its text by section."""
    return _service(request).kb_document(doc_id)


@router.post("/kb-documents", status_code=201)
def create_kb_document(body: KbDocumentCreate, request: Request, user: SignedIn) -> dict:
    """Save a new document, or a new version of one, as a draft; a lead approves it."""
    return _service(request).create_kb_document(body, user.username)


@router.post("/kb-drafts/{draft_id}/decision")
def decide_kb_draft(
    body: KbDraftDecision, request: Request, lead: Lead, draft_id: int = Path(ge=1, le=2**62)
) -> dict:
    """Approve or reject a draft that is not published yet, or withdraw a published one."""
    return _service(request).decide_kb_draft(draft_id, body, lead.username)


@router.post("/analyze", status_code=202)
def analyze(body: AnalyzeRequest, request: Request, user: SignedIn) -> dict:
    """Start an analysis in the background and return its run ID (202)."""
    incident_id = _check_visible(request, user, body.incident_id)
    run_id = _service(request).start_run(incident_id, started_by=user.username)
    return {"run_id": run_id, "status": "running"}


@router.get("/runs/{run_id}")
def get_run(run_id: OwnRun, request: Request) -> dict:
    """A run with its steps, report, reviews and pending review reasons."""
    return _service(request).get_run(run_id)


@router.get("/runs/{run_id}/evidence")
def evidence(run_id: OwnRun, request: Request) -> list[dict]:
    """The log lines the report cites, for display as plain text."""
    service = _service(request)
    return service.evidence_lines(service.get_run(run_id))


@router.post("/runs/{run_id}/review")
def review(run_id: OwnRun, body: ReviewRequest, request: Request, user: SignedIn) -> dict:
    """Approve, correct or reject a run's report."""
    decision = HumanReview(**body.model_dump(exclude={"reviews_seen"}), reviewer=user.username)
    return _service(request).review(run_id, decision, body.reviews_seen)


@router.post("/runs/{run_id}/web-suggestion/decision")
def decide_web_suggestion(
    run_id: OwnRun, body: WebDecision, request: Request, user: SignedIn
) -> dict:
    """Accept or reject the solution suggested from the web; the report does not change."""
    return _service(request).decide_web_suggestion(run_id, body, user.username)


@router.post("/runs/{run_id}/web-suggestion/kb-draft", status_code=201)
def draft_web_solution(run_id: OwnRun, request: Request, user: SignedIn) -> dict:
    """Save the accepted web solution as a known-problem draft, once its incident is fixed."""
    return _service(request).draft_web_solution(run_id, user.username)


@router.get("/quota")
def quota(request: Request) -> dict:
    """Model requests used and left today, and when the quota resets."""
    return _service(request).quota()
