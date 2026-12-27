"""Application factory. Run as exactly one process: uvicorn --factory ... --workers 1."""

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import FastAPI, HTTPException, Request
from sqlalchemy import text

from procurement.api.container import build_container
from procurement.api.middleware.audit import AuditMiddleware
from procurement.api.middleware.body_limit import UploadBodyLimitMiddleware
from procurement.api.routers import admin, auth, quotations, requests
from procurement.config import Settings, get_settings
from procurement.orchestration.persistence import open_persistence


def create_app(settings: Settings | None = None) -> FastAPI:
    settings = settings or get_settings()

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        container = build_container(settings)
        try:
            for engine in (container.app_engine, container.audit_engine):
                async with engine.connect() as connection:
                    await connection.execute(text("SELECT 1"))
            async with open_persistence(settings) as persistence:
                app.state.container = container
                app.state.persistence = persistence
                app.state.ready = True
                yield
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
    app.include_router(admin.router)

    @app.get("/health", tags=["health"])
    async def health(request: Request) -> dict[str, bool]:
        if not request.app.state.ready:
            raise HTTPException(503, "starting")
        return {"ok": True}

    return app
