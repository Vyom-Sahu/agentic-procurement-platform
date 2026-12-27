import asyncio
import json
from pathlib import Path
from typing import Any

import pytest
from langchain_core.messages import BaseMessage, HumanMessage
from langchain_core.outputs import ChatResult
from langchain_core.runnables import RunnableConfig
from langchain_core.tools import ToolException, tool
from pydantic import BaseModel

from procurement.llm import factory, fake
from procurement.llm.factory import ExtractionError, get_chat_model, structured, with_tools
from procurement.llm.fake import FakeChatModel, FakeTransportError, FixtureNotFoundError
from procurement.reliability import call_with_retry

PROMPT = [HumanMessage(content="Please answer the question.")]


class Answer(BaseModel):
    value: int


class Seam:
    """Writes fixtures and counts the calls each model role receives."""

    def __init__(self, root: Path) -> None:
        self.root = root
        self.calls = {"reasoning": 0, "fast": 0}
        self.prompts: list[list[BaseMessage]] = []

    def write(self, scenario: str, *responses: dict[str, Any], node: str = "node") -> None:
        (self.root / node).mkdir(exist_ok=True)
        path = self.root / node / f"{scenario}.json"
        path.write_text(json.dumps({"responses": responses}))


@pytest.fixture
def seam(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Seam:
    recorder = Seam(tmp_path)
    original = FakeChatModel._respond

    def counting(
        self: FakeChatModel,
        messages: list[BaseMessage],
        metadata: dict[str, Any],
        kwargs: dict[str, Any],
    ) -> ChatResult:
        recorder.calls[self.role] += 1
        recorder.prompts.append(messages)
        return original(self, messages, metadata, kwargs)

    monkeypatch.setattr(FakeChatModel, "_respond", counting)
    monkeypatch.setattr(fake, "FIXTURE_ROOT", tmp_path)
    fake.load_responses.cache_clear()
    return recorder


def config(scenario: str | None = None, node: str = "node") -> RunnableConfig:
    metadata = {"langgraph_node": node} | ({"fake_scenario": scenario} if scenario else {})
    return {"metadata": metadata}


async def test_structured_returns_the_fixture(seam: Seam) -> None:
    seam.write("demo", {"structured": {"value": 7}})
    assert await structured("reasoning", Answer)(PROMPT, config()) == Answer(value=7)
    assert seam.calls == {"reasoning": 1, "fast": 0}


async def test_transport_error_uses_the_fallback_and_no_repair(seam: Seam) -> None:
    seam.write("demo", {"structured": {"value": 1}, "fail_transport": ["reasoning"]})
    assert await structured("reasoning", Answer)(PROMPT, config()) == Answer(value=1)
    assert seam.calls == {"reasoning": 1, "fast": 1}
    assert all(len(prompt) == 1 for prompt in seam.prompts)


async def test_transport_error_on_both_models_propagates(seam: Seam) -> None:
    seam.write("demo", {"structured": {"value": 1}, "fail_transport": ["reasoning", "fast"]})
    with pytest.raises(FakeTransportError):
        await structured("reasoning", Answer)(PROMPT, config())


async def test_fast_role_has_no_fallback(seam: Seam) -> None:
    seam.write("demo", {"structured": {"value": 1}, "fail_transport": ["fast"]})
    with pytest.raises(FakeTransportError):
        await structured("fast", Answer)(PROMPT, config())
    assert seam.calls == {"reasoning": 0, "fast": 1}


async def test_invalid_output_is_repaired_once_without_fallback(seam: Seam) -> None:
    seam.write("demo", {"structured": {"value": "many"}}, {"structured": {"value": 2}})
    assert await structured("reasoning", Answer)(PROMPT, config()) == Answer(value=2)
    assert seam.calls == {"reasoning": 2, "fast": 0}
    assert "value" in str(seam.prompts[1][-1].content)
    assert '"many"' in str(seam.prompts[1][-2].content)


async def test_two_invalid_outputs_raise_extraction_error(seam: Seam) -> None:
    seam.write("demo", {"structured": {"value": "many"}})
    with pytest.raises(ExtractionError) as caught:
        await structured("reasoning", Answer)(PROMPT, config())
    assert caught.value.cause is not None
    assert seam.calls == {"reasoning": 2, "fast": 0}


async def test_concurrent_runs_keep_their_own_scenario(seam: Seam) -> None:
    seam.write("demo", {"structured": {"value": 1}})
    seam.write("small-order", {"structured": {"value": 2}})
    call = structured("reasoning", Answer)
    results = await asyncio.gather(
        call(PROMPT, config("demo")), call(PROMPT, config("small-order"))
    )
    assert [result.value for result in results] == [1, 2]


async def test_missing_scenario_falls_back_to_demo_with_a_warning(
    seam: Seam, caplog: pytest.LogCaptureFixture
) -> None:
    seam.write("demo", {"structured": {"value": 3}})
    assert (await structured("fast", Answer)(PROMPT, config("portal-down"))).value == 3
    assert "portal-down" in caplog.text
    with pytest.raises(FixtureNotFoundError):
        await structured("fast", Answer)(PROMPT, config(node="unknown"))


async def test_usage_metadata_is_deterministic(seam: Seam) -> None:
    seam.write("demo", {"text": "x" * 40})
    message = await get_chat_model("fast").ainvoke(PROMPT, config())
    assert message.usage_metadata is not None
    assert message.usage_metadata["input_tokens"] == len("Please answer the question.") // 4
    assert message.usage_metadata["output_tokens"] == 10


async def test_with_tools_scripts_tool_calls_and_falls_back(seam: Seam) -> None:
    @tool
    def lookup(sku: str) -> str:
        """Look up a sku."""
        return sku

    script = {"tool_calls": [{"name": "lookup", "args": {"sku": "A"}}]}
    seam.write("demo", {**script, "fail_transport": ["reasoning"]})
    message = await with_tools("reasoning", [lookup]).ainvoke(PROMPT, config())
    assert message.tool_calls[0]["args"] == {"sku": "A"}
    assert seam.calls == {"reasoning": 1, "fast": 1}


def test_only_transport_errors_trigger_the_fallback() -> None:
    names = {error.__name__ for error in factory.FALLBACK_EXCEPTIONS}
    assert names == {
        "APIConnectionError",
        "APITimeoutError",
        "RateLimitError",
        "InternalServerError",
        "OverloadedError",
        "FakeTransportError",
    }


class TypedToolError(ToolException):
    def __init__(self, error_type: str) -> None:
        super().__init__(error_type)
        self.error_type = error_type


class Flaky:
    def __init__(self, failures: int, error: Exception) -> None:
        self.failures, self.error, self.calls = failures, error, 0

    async def __call__(self) -> str:
        self.calls += 1
        if self.calls <= self.failures:
            raise self.error
        return "done"


async def test_retry_succeeds_on_the_third_attempt() -> None:
    outcome = await call_with_retry(Flaky(2, ToolException("x")), attempts=3, backoff_s=0)
    assert (outcome.ok, outcome.value, outcome.attempts) == (True, "done", 3)


async def test_retry_exhaustion_returns_instead_of_raising() -> None:
    outcome = await call_with_retry(Flaky(9, ToolException("x")), attempts=3, backoff_s=0)
    assert (outcome.ok, outcome.value, outcome.attempts) == (False, None, 3)
    assert isinstance(outcome.error, ToolException)


async def test_other_exceptions_propagate_immediately() -> None:
    flaky = Flaky(9, KeyError("bug"))
    with pytest.raises(KeyError):
        await call_with_retry(flaky, attempts=3, backoff_s=0)
    assert flaky.calls == 1


@pytest.mark.parametrize("error_type", ["guard_rejected", "not_found", "statement_timeout"])
async def test_non_retryable_errors_stop_after_one_attempt(error_type: str) -> None:
    flaky = Flaky(9, TypedToolError(error_type))
    outcome = await call_with_retry(flaky, attempts=3, backoff_s=0)
    assert (outcome.ok, outcome.attempts, flaky.calls) == (False, 1, 1)
