"""FastAPI application: wiring, startup, and error handling.

    uv run uvicorn rca.api.main:app            (host)    |   docker compose up -d api   (Docker)

Startup builds the dependencies, opens the checkpointer, warms the embedder (so the first
search is fast) and fails any run left "running" by a previous process.
"""

import logging
from collections.abc import AsyncIterator, Callable
from contextlib import asynccontextmanager

import psycopg
from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from psycopg_pool import PoolTimeout

from rca.api.routes import router
from rca.config import get_settings
from rca.orchestration.graph import make_checkpointer
from rca.services.deps import build_deps
from rca.services.rca_service import Conflict, NotFound, RCAService

log = logging.getLogger("rca.api")
MAX_BODY_BYTES = 64 * 1024


def _default_service() -> tuple[RCAService, Callable[[], None]]:
    settings = get_settings()
    deps = build_deps(settings)
    pool, saver = make_checkpointer(settings)
    service = RCAService(deps, saver)
    warm_up = getattr(deps.embedder, "warm_up", None)  # test embedders have none
    if warm_up:
        warm_up()
    service.sweep_orphans()

    def close() -> None:
        service.shutdown()
        pool.close()
        deps.close()

    return service, close


def create_app(service_factory: Callable[[], tuple[RCAService, Callable[[], None]]] | None = None):
    factory = service_factory or _default_service

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        service, close = factory()
        app.state.service = service
        try:
            yield
        finally:
            close()

    app = FastAPI(title="RCA Assistant", version="0.1.0", lifespan=lifespan)

    @app.middleware("http")
    async def limit_body(request: Request, call_next):
        declared = request.headers.get("content-length")
        if declared and declared.isdigit() and int(declared) > MAX_BODY_BYTES:
            return JSONResponse({"error": "request body larger than 64 KB"}, status_code=413)
        if request.method in ("POST", "PUT", "PATCH"):
            body = await request.body()  # also covers chunked bodies with no length header
            if len(body) > MAX_BODY_BYTES:
                return JSONResponse({"error": "request body larger than 64 KB"}, status_code=413)
        return await call_next(request)

    @app.exception_handler(RequestValidationError)
    async def invalid(_: Request, exc: RequestValidationError) -> JSONResponse:
        errors = [{"loc": error.get("loc"), "msg": error.get("msg")} for error in exc.errors()]
        body = {"error": "invalid request", "details": errors[:10]}
        return JSONResponse(body, status_code=422)

    @app.exception_handler(NotFound)
    async def not_found(_: Request, exc: NotFound) -> JSONResponse:
        return JSONResponse({"error": str(exc)}, status_code=404)

    @app.exception_handler(Conflict)
    async def conflict(_: Request, exc: Conflict) -> JSONResponse:
        return JSONResponse({"error": str(exc)}, status_code=409)

    @app.exception_handler(psycopg.OperationalError)
    @app.exception_handler(PoolTimeout)
    async def db_down(_: Request, exc: Exception) -> JSONResponse:
        log.warning("database unavailable: %s", type(exc).__name__)
        return JSONResponse({"error": "database unavailable, try again shortly"}, status_code=503)

    @app.exception_handler(Exception)
    async def unexpected(_: Request, exc: Exception) -> JSONResponse:
        log.exception("unhandled error")
        return JSONResponse({"error": "internal error"}, status_code=500)

    app.include_router(router)
    return app


app = create_app()
