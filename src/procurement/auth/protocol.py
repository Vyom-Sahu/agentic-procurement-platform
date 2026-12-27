"""The identity seam: replace the TokenVerifier to connect a corporate OIDC provider."""

from typing import Protocol
from uuid import UUID

from pydantic import BaseModel

ROLE_SCOPES: dict[str, tuple[str, ...]] = {
    "requester": ("requests:write", "requests:read"),
    "approver": ("requests:write", "requests:read", "approvals:decide"),
    "admin": ("requests:write", "requests:read", "approvals:decide", "admin:read"),
}


class Principal(BaseModel):
    user_id: UUID
    email: str
    roles: list[str]
    scopes: list[str]

    @property
    def sees_all_requests(self) -> bool:
        return "approvals:decide" in self.scopes


class InvalidToken(Exception):
    """The bearer token is missing a claim, expired, forged or meant for someone else."""


class TokenVerifier(Protocol):
    async def verify(self, token: str) -> Principal: ...


def scopes_for(roles: list[str]) -> list[str]:
    return sorted({scope for role in roles for scope in ROLE_SCOPES.get(role, ())})
