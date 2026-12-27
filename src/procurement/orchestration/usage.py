"""Tokens, time and cost of a run, summed from its timeline."""

from collections.abc import Sequence
from datetime import UTC, datetime
from typing import Any, Literal
from uuid import UUID

from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from procurement.config import ModelPrice, Settings
from procurement.db.models import Run, RunEvent


class ModelUsage(BaseModel):
    calls: int = 0
    input_tokens: int = 0
    output_tokens: int = 0


class RunUsage(BaseModel):
    """Costs are null when any price is unknown: an estimate is computed or absent, not guessed."""

    llm_calls: int
    input_tokens: int
    output_tokens: int
    by_model: dict[str, ModelUsage]
    extraction_cache_hits: int
    extraction_cache_misses: int
    # Cached extractions make repeated requests cheaper, so costs are compared per kind.
    request_kind: Literal["first", "repeat", "mixed"]
    wall_time_s: float | None
    estimated_cost_usd: float | None
    extraction_cost_usd: float | None
    estimated_cost_inr: float | None


async def summarize_usage(session: AsyncSession, run_id: UUID, settings: Settings) -> RunUsage:
    run = await session.get_one(Run, run_id)
    calls = await session.scalars(
        select(RunEvent.payload)
        .where(RunEvent.run_id == run_id, RunEvent.event_type == "llm_call")
        .order_by(RunEvent.seq)
    )
    return usage_of(calls.all(), run.started_at, run.finished_at, settings)


def usage_of(
    calls: Sequence[dict[str, Any]],
    started_at: datetime | None,
    finished_at: datetime | None,
    settings: Settings,
) -> RunUsage:
    extractions = [call for call in calls if call["source"] == "mcp:documents"]
    hits = sum(1 for call in extractions if call["cache_hit"])
    misses = len(extractions) - hits
    # A cached extraction called no model.
    made = [call for call in calls if not call["cache_hit"]]
    by_model: dict[str, ModelUsage] = {}
    for call in made:
        entry = by_model.setdefault(call["model"], ModelUsage())
        entry.calls += 1
        entry.input_tokens += call["input_tokens"]
        entry.output_tokens += call["output_tokens"]

    prices = settings.model_prices_usd_per_mtok
    cost = _cost_usd(made, prices)
    rate = settings.usd_inr_rate
    wall_time = ((finished_at or datetime.now(UTC)) - started_at) if started_at else None
    return RunUsage(
        llm_calls=len(made),
        input_tokens=sum(call["input_tokens"] for call in made),
        output_tokens=sum(call["output_tokens"] for call in made),
        by_model=by_model,
        extraction_cache_hits=hits,
        extraction_cache_misses=misses,
        request_kind="first" if hits == 0 else "repeat" if misses == 0 else "mixed",
        wall_time_s=round(wall_time.total_seconds(), 3) if wall_time else None,
        estimated_cost_usd=cost,
        extraction_cost_usd=_cost_usd(
            [call for call in made if call["source"] == "mcp:documents"], prices
        ),
        estimated_cost_inr=None if cost is None or rate is None else round(cost * rate, 4),
    )


def _cost_usd(calls: Sequence[dict[str, Any]], prices: dict[str, ModelPrice]) -> float | None:
    total = 0.0
    for call in calls:
        price = prices.get(call["model"])
        if price is None or call["provider"] == "fake":
            return None
        total += call["input_tokens"] / 1e6 * price.input
        total += call["output_tokens"] / 1e6 * price.output
    return round(total, 6)
