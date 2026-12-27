"""Deterministic chat model driven by JSON fixtures; needs no API key or network.

Fixtures live in fixtures/llm/<node>/<scenario>.json as {"responses": [...]}. The scenario is read
from the run metadata, so one process serves different scenarios concurrently. The response is
picked by the number of assistant messages already in the prompt: a first call gets the first
response, a repair or redraft (which appends the previous answer) gets the next, and the last
response repeats. A response holds one of:
  structured      arguments for the requested output schema
  tool_calls      scripted calls, [{"name": ..., "args": {...}}]
  text            plain text
and optionally fail_transport, the list of model roles that raise FakeTransportError.
"""

import json
import logging
from functools import lru_cache
from pathlib import Path
from typing import Any, Literal

from langchain_core.callbacks import AsyncCallbackManagerForLLMRun, CallbackManagerForLLMRun
from langchain_core.language_models import BaseChatModel, LanguageModelInput
from langchain_core.messages import AIMessage, BaseMessage
from langchain_core.outputs import ChatGeneration, ChatResult
from langchain_core.runnables import Runnable
from langchain_core.utils.function_calling import convert_to_openai_tool
from pydantic import Field

from procurement.config import get_settings

logger = logging.getLogger(__name__)

FIXTURE_ROOT = Path(__file__).resolve().parents[1] / "fixtures" / "llm"
DEFAULT_SCENARIO = "demo"
CANONICAL_SCENARIOS = (
    "demo",
    "demo-repeat",
    "small-order",
    "over-budget",
    "portal-down",
    "invalid-plan",
    "guard-redraft",
    "guard-reject-twice",
)

ModelRole = Literal["reasoning", "fast"]


class FakeTransportError(Exception):
    """Simulated API connection failure."""


class FixtureNotFoundError(LookupError):
    """Neither the scenario nor the demo fixture exists for a node."""


@lru_cache(maxsize=256)
def load_responses(root: Path, node: str, scenario: str) -> list[dict[str, Any]]:
    path = root / node / f"{scenario}.json"
    if not path.is_file():
        fallback = root / node / f"{DEFAULT_SCENARIO}.json"
        if not fallback.is_file():
            raise FixtureNotFoundError(f"no fake LLM fixture for node {node!r} ({path})")
        logger.warning("no %s fixture for node %s, using %s", scenario, node, DEFAULT_SCENARIO)
        path = fallback
    responses: list[dict[str, Any]] = json.loads(path.read_text(encoding="utf-8"))["responses"]
    return responses


class FakeChatModel(BaseChatModel):
    role: ModelRole
    model_name: str
    fixture_root: Path = Field(default_factory=lambda: FIXTURE_ROOT)

    @property
    def _llm_type(self) -> str:
        return "fake"

    def bind_tools(
        self, tools: Any, *, tool_choice: str | None = None, **kwargs: Any
    ) -> Runnable[LanguageModelInput, AIMessage]:
        names = [convert_to_openai_tool(tool)["function"]["name"] for tool in tools]
        return self.bind(tool_names=names, **kwargs)

    def _generate(
        self,
        messages: list[BaseMessage],
        stop: list[str] | None = None,
        run_manager: CallbackManagerForLLMRun | None = None,
        **kwargs: Any,
    ) -> ChatResult:
        return self._respond(messages, run_manager.metadata if run_manager else {}, kwargs)

    async def _agenerate(
        self,
        messages: list[BaseMessage],
        stop: list[str] | None = None,
        run_manager: AsyncCallbackManagerForLLMRun | None = None,
        **kwargs: Any,
    ) -> ChatResult:
        return self._respond(messages, run_manager.metadata if run_manager else {}, kwargs)

    def _respond(
        self, messages: list[BaseMessage], metadata: dict[str, Any], kwargs: dict[str, Any]
    ) -> ChatResult:
        node = metadata.get("langgraph_node")
        if not node:
            raise FixtureNotFoundError("the fake model needs langgraph_node in the run metadata")
        scenario = metadata.get("fake_scenario") or get_settings().fake_scenario
        responses = load_responses(self.fixture_root, str(node), str(scenario))
        answered = sum(isinstance(message, AIMessage) for message in messages)
        response = responses[min(answered, len(responses) - 1)]
        if self.role in response.get("fail_transport", []):
            raise FakeTransportError(f"simulated connection failure ({self.role} model)")
        message = self._to_message(response, kwargs.get("tool_names", []))
        prompt_chars = sum(len(str(item.content)) for item in messages)
        output_chars = len(json.dumps(message.tool_calls)) if message.tool_calls else 0
        output_chars += len(str(message.content))
        message.usage_metadata = {
            "input_tokens": prompt_chars // 4,
            "output_tokens": output_chars // 4,
            "total_tokens": prompt_chars // 4 + output_chars // 4,
        }
        message.response_metadata = {"model_name": self.model_name, "model_provider": "fake"}
        return ChatResult(generations=[ChatGeneration(message=message)])

    @staticmethod
    def _to_message(response: dict[str, Any], tool_names: list[str]) -> AIMessage:
        calls = response.get("tool_calls", [])
        if "structured" in response:
            if not tool_names:
                raise ValueError("a structured fixture was used without an output schema")
            calls = [{"name": tool_names[0], "args": response["structured"]}]
        return AIMessage(
            content=response.get("text", ""),
            tool_calls=[
                {"name": call["name"], "args": call["args"], "id": f"fake-{index}"}
                for index, call in enumerate(calls)
            ],
        )
