"""Shared fixtures. The default tier always runs on the fake provider, whatever .env says."""

from collections.abc import Iterator

import pytest

from procurement.config import get_settings


@pytest.fixture(autouse=True)
def fake_provider(
    request: pytest.FixtureRequest, monkeypatch: pytest.MonkeyPatch
) -> Iterator[None]:
    if request.node.get_closest_marker("live") is None:
        monkeypatch.setenv("LLM_PROVIDER", "fake")
        monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    get_settings.cache_clear()
    yield
    get_settings.cache_clear()
