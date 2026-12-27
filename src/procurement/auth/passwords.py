"""Password hashing with bcrypt."""

import asyncio

import bcrypt

COST = 12
# Checked when the user does not exist, so both cases take the same time.
_UNKNOWN_USER_HASH = bcrypt.hashpw(b"unknown user", bcrypt.gensalt(COST))


def hash_password(password: str) -> str:
    return bcrypt.hashpw(password.encode("utf-8"), bcrypt.gensalt(COST)).decode("ascii")


async def verify_password(password: str, password_hash: str | None) -> bool:
    encoded = password.encode("utf-8")
    if len(encoded) > 72:
        return False
    stored = password_hash.encode("ascii") if password_hash else _UNKNOWN_USER_HASH
    matches = await asyncio.to_thread(bcrypt.checkpw, encoded, stored)
    return matches and password_hash is not None
