"""Local HS256 tokens. They live 30 minutes by default and there is no refresh token."""

from datetime import UTC, datetime, timedelta
from uuid import UUID

import jwt
from pydantic import ValidationError

from procurement.auth.protocol import InvalidToken, Principal, scopes_for
from procurement.config import Settings

ALGORITHM = "HS256"
LEEWAY_S = 30


class LocalHS256Verifier:
    def __init__(self, settings: Settings) -> None:
        self._key = settings.require("jwt_secret")
        self._issuer = settings.jwt_issuer
        self._audience = settings.jwt_audience

    async def verify(self, token: str) -> Principal:
        try:
            claims = jwt.decode(
                token,
                self._key,
                algorithms=[ALGORITHM],
                issuer=self._issuer,
                audience=self._audience,
                leeway=LEEWAY_S,
                options={"require": ["exp", "iat", "iss", "aud", "sub"]},
            )
            return Principal(
                user_id=claims["sub"],
                email=claims["email"],
                roles=claims["roles"],
                scopes=claims["scopes"],
            )
        except (jwt.InvalidTokenError, KeyError, ValidationError) as error:
            raise InvalidToken("invalid or expired token") from error


def issue_token(settings: Settings, *, user_id: UUID, email: str, roles: list[str]) -> str:
    now = datetime.now(UTC)
    claims = {
        "sub": str(user_id),
        "email": email,
        "roles": roles,
        "scopes": scopes_for(roles),
        "iss": settings.jwt_issuer,
        "aud": settings.jwt_audience,
        "iat": now,
        "exp": now + timedelta(minutes=settings.jwt_ttl_minutes),
    }
    return jwt.encode(claims, settings.require("jwt_secret"), algorithm=ALGORITHM)
