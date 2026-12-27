"""Request dependencies: container, database session and the authenticated principal."""

from collections.abc import AsyncIterator
from typing import Annotated, Any

from fastapi import Depends, HTTPException, Request, Security
from fastapi.security import OAuth2PasswordBearer, SecurityScopes
from sqlalchemy.ext.asyncio import AsyncSession

from procurement.api.container import Container, get_container
from procurement.api.run_engine import RunEngine
from procurement.auth.protocol import ROLE_SCOPES, InvalidToken, Principal

oauth2_scheme = OAuth2PasswordBearer(
    tokenUrl="auth/token",
    scopes={scope: scope for scopes in ROLE_SCOPES.values() for scope in scopes},
)

ContainerDep = Annotated[Container, Depends(get_container)]


def get_run_engine(request: Request) -> RunEngine:
    engine: RunEngine = request.app.state.run_engine
    return engine


RunEngineDep = Annotated[RunEngine, Depends(get_run_engine)]


async def get_session(container: ContainerDep) -> AsyncIterator[AsyncSession]:
    async with AsyncSession(container.app_engine, expire_on_commit=False) as session:
        yield session


SessionDep = Annotated[AsyncSession, Depends(get_session)]


async def get_principal(
    request: Request,
    security_scopes: SecurityScopes,
    token: Annotated[str, Depends(oauth2_scheme)],
    container: ContainerDep,
) -> Principal:
    try:
        principal = await container.verifier.verify(token)
    except InvalidToken as error:
        raise HTTPException(401, str(error), {"WWW-Authenticate": "Bearer"}) from error
    # Read by the audit middleware once the response has been produced.
    request.state.principal = principal
    if missing := set(security_scopes.scopes) - set(principal.scopes):
        raise HTTPException(403, f"missing scope: {', '.join(sorted(missing))}")
    return principal


def require_scopes(*scopes: str) -> Any:
    """Dependency marker returning the principal, or 403 when a scope is missing."""
    return Security(get_principal, scopes=list(scopes))
