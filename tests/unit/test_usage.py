from datetime import UTC, datetime, timedelta
from typing import Any

import pytest

from procurement.config import ModelPrice, Settings
from procurement.orchestration.usage import usage_of

START = datetime(2026, 1, 1, tzinfo=UTC)
PRICES = {
    "big": ModelPrice(input=3.0, output=15.0),
    "small": ModelPrice(input=1.0, output=5.0),
}


def call(model: str, tokens_in: int, tokens_out: int, **changes: Any) -> dict[str, Any]:
    return {
        "model": model,
        "provider": "anthropic",
        "input_tokens": tokens_in,
        "output_tokens": tokens_out,
        "source": "graph",
        "cache_hit": False,
        **changes,
    }


def extraction(cache_hit: bool = False, model: str = "big") -> dict[str, Any]:
    tokens = (0, 0) if cache_hit else (2000, 400)
    return call(model, *tokens, source="mcp:documents", cache_hit=cache_hit)


def settings(**changes: Any) -> Settings:
    return Settings(model_prices_usd_per_mtok=PRICES, **changes)


def test_priced_run() -> None:
    calls = [call("big", 10_000, 1_000), call("small", 4_000, 200), extraction()]
    end = START + timedelta(seconds=12.5)
    usage = usage_of(calls, START, end, settings(usd_inr_rate=90))
    # 0.030 + 0.015, then 0.004 + 0.001, then 0.006 + 0.006
    assert usage.estimated_cost_usd == pytest.approx(0.062)
    assert usage.extraction_cost_usd == pytest.approx(0.012)
    assert usage.estimated_cost_inr == pytest.approx(5.58)
    assert (usage.llm_calls, usage.input_tokens, usage.output_tokens) == (3, 16_000, 1_600)
    assert usage.by_model["big"].calls == 2
    assert usage.wall_time_s == 12.5
    assert usage.request_kind == "first"


def test_unknown_price_or_fake_provider_gives_no_cost() -> None:
    unknown = usage_of([call("big", 1, 1), call("other", 1, 1)], START, START, settings())
    assert (unknown.estimated_cost_usd, unknown.estimated_cost_inr) == (None, None)
    fake = usage_of([call("big", 1, 1, provider="fake")], START, START, settings())
    assert fake.estimated_cost_usd is None


def test_cached_extractions_need_no_price() -> None:
    cached = extraction(cache_hit=True, model="unpriced")
    usage = usage_of([call("small", 1_000_000, 0), cached], START, START, settings())
    assert (usage.estimated_cost_usd, usage.estimated_cost_inr) == (1.0, None)
    assert (usage.extraction_cache_hits, usage.extraction_cache_misses) == (1, 0)
    assert (usage.request_kind, usage.llm_calls) == ("repeat", 1)
    mixed = usage_of([cached, extraction()], START, START, settings())
    assert mixed.request_kind == "mixed"


def test_run_that_has_not_started() -> None:
    usage = usage_of([], None, None, settings())
    assert (usage.wall_time_s, usage.estimated_cost_usd, usage.request_kind) == (None, 0.0, "first")
