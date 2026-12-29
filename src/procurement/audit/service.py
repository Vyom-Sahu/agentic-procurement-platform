"""Tamper-evident audit log.

Every record stores the exact text that was hashed together with the previous record's hash, so
editing, reordering or moving a stored record is detectable. Cutting off the end of a chain is
not self-detectable: verify_chain returns the length for comparison with an external note.
"""

import hashlib
import json
from collections.abc import AsyncIterator, Sequence
from datetime import UTC, datetime
from typing import Any, Literal

from pydantic import BaseModel, Field
from sqlalchemy import insert, select, text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncConnection, AsyncEngine, AsyncSession

from procurement.audit.redaction import redact
from procurement.db.models import AuditLog

CHAINS = ("api", "orchestrator", "erp-sql", "documents", "supplier-api")

# First key of the two-integer advisory locks: 1 = audit chains, 2 = runs.
AUDIT_LOCK_CLASS = 1


class AuditEvent(BaseModel):
    actor_type: Literal["user", "agent", "mcp", "system"]
    actor_id: str
    event_type: str
    resource: str
    details: dict[str, Any] = Field(default_factory=dict)


class ChainStatus(BaseModel):
    ok: bool
    length: int
    first_bad_seq: int | None = None


def genesis_hash(chain_id: str) -> bytes:
    return hashlib.sha256(chain_id.encode("utf-8")).digest()


def record_hash(canonical: str, prev_hash: bytes) -> bytes:
    return hashlib.sha256(canonical.encode("utf-8") + prev_hash).digest()


def storable(value: Any) -> Any:
    """Return a copy whose text Postgres can hold: escapes lone surrogates and NUL characters."""
    if isinstance(value, str):
        return value.encode("utf-8", "backslashreplace").decode("utf-8").replace("\x00", "\\x00")
    if isinstance(value, dict):
        return {storable(key): storable(item) for key, item in value.items()}
    if isinstance(value, list | tuple):
        return [storable(item) for item in value]
    return value


def canonicalize(chain_id: str, seq: int, ts: datetime, event: AuditEvent) -> str:
    record = {
        **redact(event.model_dump(mode="json")),
        "chain_id": chain_id,
        "chain_seq": seq,
        "ts": ts.isoformat(),
    }
    return json.dumps(record, sort_keys=True, separators=(",", ":"), ensure_ascii=False)


class AuditService:
    """Appends to and verifies chains; the engine must connect as audit_writer."""

    def __init__(self, engine: AsyncEngine) -> None:
        self._engine = engine

    async def append(self, chain_id: str, event: AuditEvent) -> int:
        """Append one record and return its id."""
        return await self._append(chain_id, event, once=False)

    async def append_once(self, chain_id: str, event: AuditEvent) -> int:
        """Append unless the chain already has this (resource, event_type); return the id."""
        return await self._append(chain_id, event, once=True)

    async def _append(self, chain_id: str, event: AuditEvent, *, once: bool) -> int:
        event = event.model_copy(update=storable(dict(event)))
        try:
            return await self._append_locked(chain_id, event, once=once)
        except IntegrityError:
            return await self._append_locked(chain_id, event, once=once)

    async def _append_locked(self, chain_id: str, event: AuditEvent, *, once: bool) -> int:
        async with self._engine.begin() as connection:
            await connection.execute(
                text("SELECT pg_advisory_xact_lock(:class, hashtext(:chain))"),
                {"class": AUDIT_LOCK_CLASS, "chain": chain_id},
            )
            if once and (existing := await self._find(connection, chain_id, event)) is not None:
                return existing
            last = (
                await connection.execute(
                    select(AuditLog.chain_seq, AuditLog.record_hash)
                    .where(AuditLog.chain_id == chain_id)
                    .order_by(AuditLog.chain_seq.desc())
                    .limit(1)
                )
            ).first()
            seq, prev_hash = (last[0] + 1, last[1]) if last else (1, genesis_hash(chain_id))
            ts = datetime.now(UTC)
            canonical = canonicalize(chain_id, seq, ts, event)
            result = await connection.execute(
                insert(AuditLog)
                .values(
                    chain_id=chain_id,
                    chain_seq=seq,
                    ts=ts,
                    actor_type=event.actor_type,
                    actor_id=event.actor_id,
                    event_type=event.event_type,
                    resource=event.resource,
                    canonical=canonical,
                    prev_hash=prev_hash,
                    record_hash=record_hash(canonical, prev_hash),
                )
                .returning(AuditLog.id)
            )
            return result.scalar_one()

    @staticmethod
    async def _find(connection: AsyncConnection, chain_id: str, event: AuditEvent) -> int | None:
        return await connection.scalar(
            select(AuditLog.id)
            .where(
                AuditLog.chain_id == chain_id,
                AuditLog.resource == event.resource,
                AuditLog.event_type == event.event_type,
            )
            .limit(1)
        )

    async def verify_chain(self, chain_id: str) -> ChainStatus:
        """Recompute the whole chain from the stored text and compare it with the columns."""
        length = 0
        expected_prev = genesis_hash(chain_id)
        async with self._engine.connect() as connection:
            rows = await connection.stream(
                select(AuditLog.__table__)
                .where(AuditLog.chain_id == chain_id)
                .order_by(AuditLog.chain_seq)
            )
            first_bad: int | None = None
            async for row in rows.mappings():
                length += 1
                if first_bad is not None:
                    continue
                if (
                    row["chain_seq"] != length
                    or row["prev_hash"] != expected_prev
                    or row["record_hash"] != record_hash(row["canonical"], expected_prev)
                    or not _columns_match(dict(row))
                ):
                    first_bad = row["chain_seq"]
                expected_prev = row["record_hash"]
        return ChainStatus(ok=first_bad is None, length=length, first_bad_seq=first_bad)

    async def verify_all(self) -> AsyncIterator[tuple[str, ChainStatus]]:
        for chain_id in CHAINS:
            yield chain_id, await self.verify_chain(chain_id)

    async def search(
        self,
        *,
        actor_id: str | None = None,
        event_type: str | None = None,
        chain_id: str | None = None,
        since: datetime | None = None,
        before_id: int | None = None,
        limit: int = 50,
    ) -> Sequence[AuditLog]:
        """Return matching records, newest first, older than before_id."""
        query = select(AuditLog).order_by(AuditLog.id.desc()).limit(limit)
        if actor_id is not None:
            query = query.where(AuditLog.actor_id == actor_id)
        if event_type is not None:
            query = query.where(AuditLog.event_type == event_type)
        if chain_id is not None:
            query = query.where(AuditLog.chain_id == chain_id)
        if since is not None:
            query = query.where(AuditLog.ts >= since)
        if before_id is not None:
            query = query.where(AuditLog.id < before_id)
        async with AsyncSession(self._engine) as session:
            return (await session.scalars(query)).all()


def _columns_match(row: dict[str, Any]) -> bool:
    try:
        record = json.loads(row["canonical"])
        same_time = datetime.fromisoformat(record["ts"]) == row["ts"]
    except (ValueError, KeyError, TypeError):
        return False
    names = ("chain_id", "chain_seq", "actor_type", "actor_id", "event_type", "resource")
    return same_time and all(record.get(name) == row[name] for name in names)
