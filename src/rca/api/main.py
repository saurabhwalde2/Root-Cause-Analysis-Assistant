"""FastAPI application: wiring, startup, and error handling.

    uv run uvicorn rca.api.main:app            (host)    |   docker compose up -d api   (Docker)

Startup builds the dependencies, opens the checkpointer, warms the embedder (so the first
search is fast) and fails any run left "running" by a previous process.
"""

import logging
import math
import re
import threading
import time
from collections import deque
from collections.abc import AsyncIterator, Awaitable, Callable
from contextlib import asynccontextmanager

import psycopg
from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse, Response
from psycopg_pool import PoolTimeout
from starlette.middleware.trustedhost import TrustedHostMiddleware

from rca.api.routes import TooManyRequests, public, router
from rca.config import get_settings
from rca.db.pool import DatabaseClaim
from rca.log_format import configure_logging
from rca.orchestration.graph import make_checkpointer
from rca.services.accounts import Accounts, NotAllowed, NotSignedIn
from rca.services.deps import build_deps
from rca.services.rca_service import Busy, Conflict, InvalidInput, NotFound, RCAService

log = logging.getLogger("rca.api")
MAX_BODY_BYTES = 64 * 1024
# A log file may have 2 MB; quotes and line breaks take twice the room inside the request.
MAX_LOGS_BODY_BYTES = 4 * 1024 * 1024 + MAX_BODY_BYTES
LOGS_PATH = re.compile(r"/incidents/[^/]+/logs")
DRAIN_LIMIT_BYTES = 1024 * 1024  # bigger bodies are refused without being read
# The API is bound to 127.0.0.1. A web page can still point its own domain there (DNS rebinding),
# so requests must also name the API by one of these hosts.
# "api" is the service name the UI container uses inside Docker Compose.
ALLOWED_HOSTS = ["127.0.0.1", "localhost", "api"]
RATE_WINDOW_S = 60.0
SIGN_INS_PER_MIN = 10  # for one username, so a password cannot be guessed by trying many
ALL_SIGN_INS_PER_MIN = 60  # for everyone together: each one costs about a second of work


class PostRateLimiter:
    """Counts requests per client (a username) over a sliding minute.

    In-process and in memory: the API is one process, so it needs no shared store.
    """

    def __init__(self, per_minute: int) -> None:
        """Allow `per_minute` POSTs per client per minute; 0 or less turns the limit off."""
        self.per_minute = per_minute
        self._seen: dict[str, deque[float]] = {}
        self._logged: dict[str, float] = {}  # when each client's refusals were last logged
        self._lock = threading.Lock()

    def wait_s(self, client: str, now: float | None = None, count: bool = True) -> int:
        """0 if `client` may POST now, else whole seconds until it may.

        An allowed POST is counted, unless `count` is false: then this only looks.
        """
        if self.per_minute <= 0:
            return 0
        now = time.monotonic() if now is None else now
        with self._lock:
            if len(self._seen) > 1000:  # made-up usernames must not pile up
                self._seen = {
                    name: stamps
                    for name, stamps in self._seen.items()
                    if stamps and now - stamps[-1] < RATE_WINDOW_S
                }
                self._logged = {name: at for name, at in self._logged.items() if name in self._seen}
            stamps = self._seen.get(client, deque())
            while stamps and now - stamps[0] >= RATE_WINDOW_S:
                stamps.popleft()
            if len(stamps) >= self.per_minute:
                if now - self._logged.get(client, -RATE_WINDOW_S) >= RATE_WINDOW_S:
                    self._logged[client] = now
                    log.warning(
                        "requests refused: over %d a minute from one client", self.per_minute
                    )
                return max(1, math.ceil(RATE_WINDOW_S - (now - stamps[0])))
            if count:
                stamps.append(now)
                self._seen[client] = stamps
            return 0


def _default_service() -> tuple[RCAService, Callable[[], None]]:
    """Build the real service and its shutdown function (tests pass their own factory)."""
    settings = get_settings()
    configure_logging(settings.log_level)
    claim = DatabaseClaim(settings)
    deps = build_deps(settings)
    pool, saver = make_checkpointer(settings)
    service = RCAService(deps, saver, workers=settings.run_workers)
    service.claim = claim
    warm_up = getattr(deps.embedder, "warm_up", None)  # test embedders have none
    if warm_up:
        warm_up()
    service.recover_runs()

    def close() -> None:
        """Stop the run workers, close every pool, then let another process start."""
        service.shutdown()
        pool.close()
        deps.close()
        claim.close()

    return service, close


def create_app(
    service_factory: Callable[[], tuple[RCAService, Callable[[], None]]] | None = None,
) -> FastAPI:
    """The FastAPI app with its routes, body limit and error mapping.

    `service_factory` builds the service at startup and returns it with a close function.
    """
    factory = service_factory or _default_service

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        """Create the service on startup and close it on shutdown."""
        service, close = factory()
        app.state.service = service
        app.state.accounts = Accounts(service.deps.repo)
        app.state.post_limiter = PostRateLimiter(service.deps.settings.api_post_per_min)
        app.state.sign_ins = PostRateLimiter(SIGN_INS_PER_MIN)
        app.state.all_sign_ins = PostRateLimiter(ALL_SIGN_INS_PER_MIN)
        try:
            yield
        finally:
            close()

    # No /docs or /openapi.json: they would answer without a session.
    app = FastAPI(title="RCA Assistant", version="0.1.0", lifespan=lifespan, openapi_url=None)

    @app.middleware("http")
    async def limit_body(
        request: Request, call_next: Callable[[Request], Awaitable[Response]]
    ) -> Response:
        """Answer 413 to bodies over 64 KB (4 MB for logs), declared or chunked."""
        is_logs = LOGS_PATH.fullmatch(request.url.path) is not None
        limit = MAX_LOGS_BODY_BYTES if is_logs else MAX_BODY_BYTES
        too_large = {"error": f"request body larger than {'4 MB' if is_logs else '64 KB'}"}
        declared = request.headers.get("content-length")
        if declared and declared.isdigit() and int(declared) > limit:
            if int(declared) <= DRAIN_LIMIT_BYTES:
                await request.body()  # read it, or the socket is reset before the 413 arrives
            return JSONResponse(too_large, status_code=413)
        if request.method in ("POST", "PUT", "PATCH"):
            body = bytearray()
            async for chunk in request.stream():  # a chunked body does not state its size
                body += chunk
                if len(body) > limit:
                    return JSONResponse(too_large, status_code=413)
            request._body = bytes(body)  # where Starlette looks for a body that was already read
        return await call_next(request)

    # Added last, so it runs first: a request with a foreign Host gets 400 before its body is read.
    app.add_middleware(TrustedHostMiddleware, allowed_hosts=ALLOWED_HOSTS)

    @app.exception_handler(RequestValidationError)
    async def invalid(_: Request, exc: RequestValidationError) -> JSONResponse:
        """422 with the first validation errors, never the request body."""
        errors = [{"loc": error.get("loc"), "msg": error.get("msg")} for error in exc.errors()]
        body = {"error": "invalid request", "details": errors[:10]}
        return JSONResponse(body, status_code=422)

    @app.exception_handler(NotSignedIn)
    async def not_signed_in(_: Request, exc: NotSignedIn) -> JSONResponse:
        """401 without a session, or for a wrong username or password."""
        headers = {"WWW-Authenticate": "Bearer"}
        return JSONResponse({"error": str(exc)}, status_code=401, headers=headers)

    @app.exception_handler(NotAllowed)
    async def not_allowed(_: Request, exc: NotAllowed) -> JSONResponse:
        """403 when only a lead may do this, or the current password is wrong."""
        return JSONResponse({"error": str(exc)}, status_code=403)

    @app.exception_handler(TooManyRequests)
    async def too_many(_: Request, exc: TooManyRequests) -> JSONResponse:
        """429 past a limit; the client may retry after the wait."""
        headers = {"Retry-After": str(exc.wait_s)}
        return JSONResponse({"error": str(exc)}, status_code=429, headers=headers)

    @app.exception_handler(NotFound)
    async def not_found(_: Request, exc: NotFound) -> JSONResponse:
        """404 for an unknown incident or run."""
        return JSONResponse({"error": str(exc)}, status_code=404)

    @app.exception_handler(Conflict)
    async def conflict(_: Request, exc: Conflict) -> JSONResponse:
        """409 when the request clashes with the current state."""
        return JSONResponse({"error": str(exc)}, status_code=409)

    @app.exception_handler(Busy)
    async def busy(_: Request, exc: Busy) -> JSONResponse:
        """429 when the run queue is full or a person is past their daily limit."""
        log.warning("analysis refused: %s", exc)
        headers = {"Retry-After": str(exc.retry_after_s)}
        return JSONResponse({"error": str(exc)}, status_code=429, headers=headers)

    @app.exception_handler(InvalidInput)
    async def unprocessable(_: Request, exc: InvalidInput) -> JSONResponse:
        """422 when valid input cannot be stored as given, e.g. too long once masked."""
        return JSONResponse({"error": str(exc)}, status_code=422)

    @app.exception_handler(psycopg.OperationalError)
    @app.exception_handler(PoolTimeout)
    async def db_down(_: Request, exc: Exception) -> JSONResponse:
        """503 while the database is unreachable."""
        log.warning("database unavailable: %s", type(exc).__name__)
        return JSONResponse({"error": "database unavailable, try again shortly"}, status_code=503)

    @app.exception_handler(Exception)
    async def unexpected(_: Request, __: Exception) -> JSONResponse:
        """500 without a stack trace in the response; the trace goes to the log."""
        log.exception("unhandled error")
        return JSONResponse({"error": "internal error"}, status_code=500)

    app.include_router(public)
    app.include_router(router)
    return app


app = create_app()
