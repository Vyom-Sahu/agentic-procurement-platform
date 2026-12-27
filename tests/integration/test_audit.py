import asyncio
import hashlib
from collections.abc import AsyncIterator
from typing import Any
from uuid import uuid4

import asyncpg
import pytest
from conftest import superuser_dsn

from procurement.audit.redaction import REDACTED, redact
from procurement.audit.service import AuditEvent, AuditService
from procurement.config import get_settings
from procurement.db.base import create_engine


def event(resource: str = "r", event_type: str = "created", **details: Any) -> AuditEvent:
    return AuditEvent(
        actor_type="user", actor_id="u1", event_type=event_type, resource=resource, details=details
    )


@pytest.fixture
async def audit(database: str) -> AsyncIterator[AuditService]:
    engine = create_engine("audit", pool_size=20)
    yield AuditService(engine)
    await engine.dispose()


@pytest.fixture
def chain() -> str:
    return f"test-{uuid4()}"


@pytest.fixture
async def superuser(database: str) -> AsyncIterator[asyncpg.Connection]:
    """A connection that bypasses the append-only trigger, as a malicious administrator could."""
    connection = await asyncpg.connect(superuser_dsn(database))
    await connection.execute("SET session_replication_role = replica")
    yield connection
    await connection.close()


async def test_concurrent_appends_form_one_contiguous_chain(
    audit: AuditService, chain: str, superuser: asyncpg.Connection
) -> None:
    await asyncio.gather(*(audit.append(chain, event(str(i))) for i in range(20)))
    rows = await superuser.fetch(
        "SELECT chain_seq FROM app.audit_log WHERE chain_id = $1 ORDER BY chain_seq", chain
    )
    assert [row["chain_seq"] for row in rows] == list(range(1, 21))
    status = await audit.verify_chain(chain)
    assert (status.ok, status.length, status.first_bad_seq) == (True, 20, None)


@pytest.mark.parametrize(
    "change",
    [
        "canonical = replace(canonical, 'created', 'removed')",
        "ts = ts + interval '1 second'",
        "actor_id = 'someone-else'",
        "record_hash = prev_hash",
    ],
)
async def test_edits_are_reported(
    audit: AuditService, chain: str, superuser: asyncpg.Connection, change: str
) -> None:
    for index in range(4):
        await audit.append(chain, event(str(index)))
    await superuser.execute(
        f"UPDATE app.audit_log SET {change} WHERE chain_id = $1 AND chain_seq = 3", chain
    )
    status = await audit.verify_chain(chain)
    assert (status.ok, status.first_bad_seq, status.length) == (False, 3, 4)


async def test_deleting_a_middle_record_is_reported(
    audit: AuditService, chain: str, superuser: asyncpg.Connection
) -> None:
    for index in range(3):
        await audit.append(chain, event(str(index)))
    await superuser.execute(
        "DELETE FROM app.audit_log WHERE chain_id = $1 AND chain_seq = 2", chain
    )
    assert (await audit.verify_chain(chain)).first_bad_seq == 3


async def test_a_record_copied_from_another_chain_is_reported(
    audit: AuditService, chain: str, superuser: asyncpg.Connection
) -> None:
    other = f"{chain}-other"
    await audit.append(chain, event("first"))
    await audit.append(other, event("a"))
    await audit.append(other, event("b"))
    await superuser.execute(
        """INSERT INTO app.audit_log (chain_id, chain_seq, ts, actor_type, actor_id, event_type,
                                      resource, canonical, prev_hash, record_hash)
           SELECT $1, 2, ts, actor_type, actor_id, event_type, resource, canonical, prev_hash,
                  record_hash
           FROM app.audit_log WHERE chain_id = $2 AND chain_seq = 2""",
        chain,
        other,
    )
    status = await audit.verify_chain(chain)
    assert (status.ok, status.first_bad_seq) == (False, 2)


async def test_mutations_are_rejected(database: str, audit: AuditService, chain: str) -> None:
    await audit.append(chain, event())
    statements = ("UPDATE app.audit_log SET resource = 'x'", "DELETE FROM app.audit_log")
    for role in ("audit", "app"):
        connection = await asyncpg.connect(get_settings().dsn(role))
        for statement in (*statements, "TRUNCATE app.audit_log"):
            with pytest.raises(asyncpg.InsufficientPrivilegeError):
                await connection.execute(statement)
        await connection.close()
    owner = await asyncpg.connect(superuser_dsn(database))
    for statement in (*statements, "TRUNCATE app.audit_log"):
        with pytest.raises(asyncpg.RaiseError, match="append-only"):
            await owner.execute(statement)
    await owner.close()


async def test_stored_text_is_exactly_what_was_hashed(
    audit: AuditService, chain: str, superuser: asyncpg.Connection
) -> None:
    # jsonb would reorder these keys and rewrite 1.0 and the escaped characters.
    await audit.append(chain, event(zeta=1.0, alpha="₹ \u2028 é", nested={"b": 1, "a": 2}))
    row = await superuser.fetchrow("SELECT * FROM app.audit_log WHERE chain_id = $1", chain)
    genesis = hashlib.sha256(chain.encode()).digest()
    assert row["prev_hash"] == genesis
    assert row["record_hash"] == hashlib.sha256(row["canonical"].encode() + genesis).digest()
    assert '"zeta":1.0' in row["canonical"]
    assert "₹" in row["canonical"]


async def test_append_once_writes_one_row(
    audit: AuditService, chain: str, superuser: asyncpg.Connection
) -> None:
    ids = await asyncio.gather(*(audit.append_once(chain, event("run-1")) for _ in range(5)))
    assert len(set(ids)) == 1
    await audit.append_once(chain, event("run-1", event_type="other"))
    count = "SELECT count(*) FROM app.audit_log WHERE chain_id = $1"
    assert await superuser.fetchval(count, chain) == 2


async def test_credentials_are_redacted_before_hashing(
    audit: AuditService, chain: str, superuser: asyncpg.Connection
) -> None:
    await audit.append(chain, event(login={"password": "hunter2"}))
    text = await superuser.fetchval(
        "SELECT canonical FROM app.audit_log WHERE chain_id = $1", chain
    )
    assert "hunter2" not in text
    assert (await audit.verify_chain(chain)).ok


def test_redaction_matches_exact_names_only() -> None:
    source = {
        "Client_Secret": "x",
        "headers": {"Cookie": "y"},
        "X-API-Key": "z",
        "list": [{"access_token": "t"}],
        "input_tokens": 12,
        "output_tokens": 3,
        "total_tokens": 15,
    }
    assert redact(source) == {
        "Client_Secret": REDACTED,
        "headers": {"Cookie": REDACTED},
        "X-API-Key": REDACTED,
        "list": [{"access_token": REDACTED}],
        "input_tokens": 12,
        "output_tokens": 3,
        "total_tokens": 15,
    }
