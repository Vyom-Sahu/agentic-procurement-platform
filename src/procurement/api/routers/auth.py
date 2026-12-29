"""Login with email and password, and the current principal."""

from typing import Annotated, Literal

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.security import OAuth2PasswordRequestForm
from pydantic import BaseModel
from sqlalchemy import select

from procurement.api.deps import ContainerDep, SessionDep, require_scopes
from procurement.auth.local import issue_token
from procurement.auth.passwords import verify_password
from procurement.auth.protocol import Principal
from procurement.db.models import User

router = APIRouter(prefix="/auth", tags=["auth"])


class TokenResponse(BaseModel):
    access_token: str
    token_type: Literal["bearer"] = "bearer"
    expires_in: int


@router.post("/token")
async def login(
    request: Request,
    form: Annotated[OAuth2PasswordRequestForm, Depends()],
    container: ContainerDep,
    session: SessionDep,
) -> TokenResponse:
    # The audit middleware records who tried to log in, never the password.
    request.state.login_username = form.username[:255]
    client = request.client.host if request.client else "unknown"
    if (wait := container.login_limiter.retry_after(client)) is not None:
        raise HTTPException(429, "too many login attempts", {"Retry-After": str(wait)})
    # Postgres text cannot hold a NUL character, so no user has such a name.
    known = "\x00" not in form.username
    query = select(User).where(User.email == form.username)
    user = await session.scalar(query) if known else None
    valid = await verify_password(form.password, user.password_hash if user else None)
    if user is None or not valid:
        raise HTTPException(401, "wrong email or password", {"WWW-Authenticate": "Bearer"})
    settings = container.settings
    token = issue_token(settings, user_id=user.id, email=user.email, roles=user.roles)
    return TokenResponse(access_token=token, expires_in=settings.jwt_ttl_minutes * 60)


@router.get("/me")
async def me(principal: Annotated[Principal, require_scopes()]) -> Principal:
    return principal
