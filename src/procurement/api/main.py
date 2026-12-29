"""Application factory. Run as exactly one process: uvicorn --factory ... --workers 1."""

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI, HTTPException, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from fastapi.staticfiles import StaticFiles
from sqlalchemy import text

from procurement.adapters.erp_writer import LocalERPWriter
from procurement.api.container import Container, build_container
from procurement.api.middleware.audit import AuditMiddleware
from procurement.api.middleware.body_limit import UploadBodyLimitMiddleware
from procurement.api.routers import admin, approvals, auth, quotations, requests, runs
from procurement.api.run_engine import RunEngine
from procurement.config import Settings, get_settings
from procurement.orchestration.graph import build_graph
from procurement.orchestration.nodes.finalize import Finalizer
from procurement.orchestration.persistence import Persistence, open_persistence
from procurement.orchestration.recovery import reconcile_orphans
from procurement.orchestration.runner import Runner

# Relative to the working directory: the repository root, or /app in the image.
CONSOLE_DIST = Path("console/dist")


def build_run_engine(container: Container, persistence: Persistence) -> RunEngine:
    writer = LocalERPWriter(container.app_engine)
    finalizer = Finalizer(container.app_engine, container.audit, writer)
    graph = build_graph(persistence.checkpointer, persistence.store, finalizer)
    return RunEngine(
        Runner(container.settings, container.app_engine, container.audit, lambda: graph)
    )


def create_app(settings: Settings | None = None) -> FastAPI:
    settings = settings or get_settings()

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        container = build_container(settings)
        try:
            for database in (container.app_engine, container.audit_engine):
                async with database.connect() as connection:
                    await connection.execute(text("SELECT 1"))
            async with open_persistence(settings) as persistence:
                engine = build_run_engine(container, persistence)
                app.state.container = container
                app.state.run_engine = engine
                try:
                    await reconcile_orphans(container.app_engine, engine)
                    app.state.ready = True
                    yield
                finally:
                    await engine.close()
        finally:
            app.state.ready = False
            await container.close()

    app = FastAPI(title="Agentic procurement platform", lifespan=lifespan)
    app.state.ready = False
    # The last middleware added runs first: the audit wraps the upload limit, so refused uploads
    # are audited too.
    app.add_middleware(
        UploadBodyLimitMiddleware,
        max_bytes=settings.upload_max_bytes + settings.upload_body_slack_bytes,
    )
    app.add_middleware(AuditMiddleware)
    app.include_router(auth.router)
    app.include_router(requests.router)
    app.include_router(quotations.router)
    app.include_router(quotations.suppliers_router)
    app.include_router(runs.router)
    app.include_router(approvals.router)
    app.include_router(admin.router)

    @app.exception_handler(RequestValidationError)
    async def invalid_request(_: Request, error: RequestValidationError) -> JSONResponse:
        # Without the rejected input: it can hold anything, even text that cannot be encoded.
        detail = [{key: item[key] for key in ("type", "loc", "msg")} for item in error.errors()]
        return JSONResponse({"detail": detail}, status_code=422)

    @app.get("/health", tags=["health"])
    async def health(request: Request) -> dict[str, bool]:
        if not request.app.state.ready:
            raise HTTPException(503, "starting")
        return {"ok": True}

    # Last, because it answers every path that no route has claimed.
    if CONSOLE_DIST.is_dir():
        app.mount("/", StaticFiles(directory=CONSOLE_DIST, html=True), name="console")
    return app
