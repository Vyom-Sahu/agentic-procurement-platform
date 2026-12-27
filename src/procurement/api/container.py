"""Shared services of one api process, reachable from every request."""

from dataclasses import dataclass, field

from fastapi import Request
from sqlalchemy.ext.asyncio import AsyncEngine

from procurement.audit.service import AuditService
from procurement.auth.local import LocalHS256Verifier
from procurement.auth.protocol import TokenVerifier
from procurement.auth.rate_limit import LoginRateLimiter
from procurement.config import Settings
from procurement.db.base import create_engine


@dataclass
class Container:
    settings: Settings
    verifier: TokenVerifier
    app_engine: AsyncEngine
    audit_engine: AsyncEngine
    login_limiter: LoginRateLimiter
    audit: AuditService = field(init=False)

    def __post_init__(self) -> None:
        self.audit = AuditService(self.audit_engine)

    async def close(self) -> None:
        await self.app_engine.dispose()
        await self.audit_engine.dispose()


def build_container(settings: Settings) -> Container:
    return Container(
        settings=settings,
        verifier=LocalHS256Verifier(settings),
        app_engine=create_engine("app", settings),
        audit_engine=create_engine("audit", settings),
        login_limiter=LoginRateLimiter(settings.login_rate_limit_per_min),
    )


def get_container(request: Request) -> Container:
    container: Container = request.app.state.container
    return container
