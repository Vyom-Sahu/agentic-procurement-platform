"""Create the four demo users. Idempotent: existing users are left unchanged."""

import asyncio
from uuid import NAMESPACE_DNS, uuid5

import asyncpg

from procurement.auth.passwords import hash_password
from procurement.config import get_settings

USERS = (
    ("requester@local", "Riya Requester", ["requester"]),
    ("approver@local", "Arun Approver", ["approver"]),
    ("approver2@local", "Anita Approver", ["approver"]),
    ("admin@local", "Dev Admin", ["admin"]),
)


async def main() -> None:
    settings = get_settings()
    password = settings.demo_password.get_secret_value()
    connection = await asyncpg.connect(settings.dsn("admin"))
    try:
        existing = {row["email"] for row in await connection.fetch("SELECT email FROM app.users")}
        for email, name, roles in USERS:
            if email in existing:
                continue
            await connection.execute(
                "INSERT INTO app.users (id, email, name, password_hash, roles) "
                "VALUES ($1, $2, $3, $4, $5) ON CONFLICT (email) DO NOTHING",
                uuid5(NAMESPACE_DNS, email),
                email,
                name,
                hash_password(password),
                roles,
            )
    finally:
        await connection.close()
    print(f"demo users ready: {', '.join(email for email, *_ in USERS)}")


if __name__ == "__main__":
    asyncio.run(main())
