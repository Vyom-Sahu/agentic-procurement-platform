"""Model factory. Fallbacks are composed per capability, never on the raw model, and only for
API or transport errors; invalid model output goes to a single repair attempt instead."""

import json
import logging
from collections.abc import Sequence
from typing import Any, Protocol, cast

import anthropic
from langchain_anthropic import ChatAnthropic
from langchain_core.language_models import BaseChatModel, LanguageModelInput
from langchain_core.messages import AIMessage, BaseMessage, HumanMessage
from langchain_core.runnables import Runnable, RunnableConfig
from langchain_core.tools import BaseTool
from pydantic import BaseModel, SecretStr

from procurement.config import get_settings
from procurement.llm.fake import FakeChatModel, FakeTransportError, ModelRole

logger = logging.getLogger(__name__)

FALLBACK_EXCEPTIONS: tuple[type[BaseException], ...] = (
    anthropic.APIConnectionError,
    anthropic.APITimeoutError,
    anthropic.RateLimitError,
    anthropic.InternalServerError,
    anthropic.OverloadedError,
    FakeTransportError,
)

# Thinking tokens count towards the limit, so leave ample room above the visible answer.
MAX_OUTPUT_TOKENS = 16_000
REQUEST_TIMEOUT_S = 120


class ExtractionError(Exception):
    """The model output still violated the schema after the single repair attempt."""

    def __init__(self, schema: type[BaseModel], cause: BaseException | None) -> None:
        super().__init__(f"model output does not match {schema.__name__}: {cause}")
        self.cause = cause


class StructuredCall[T: BaseModel](Protocol):
    async def __call__(
        self, messages: Sequence[BaseMessage], config: RunnableConfig | None = None
    ) -> T: ...


def get_chat_model(role: ModelRole) -> BaseChatModel:
    """Return the raw model of a role, without fallbacks."""
    settings = get_settings()
    name = settings.model_reasoning if role == "reasoning" else settings.model_fast
    if settings.llm_provider == "fake":
        return FakeChatModel(role=role, model_name=f"fake-{role}")
    return ChatAnthropic(
        model_name=name,
        api_key=SecretStr(settings.require("anthropic_api_key")),
        max_tokens_to_sample=MAX_OUTPUT_TOKENS,
        timeout=REQUEST_TIMEOUT_S,
        stop=None,
    )


def structured[T: BaseModel](role: ModelRole, schema: type[T]) -> StructuredCall[T]:
    """Return an async callable producing a validated schema instance.

    Raises ExtractionError when the output is still invalid after one repair.
    """

    def parser(model_role: ModelRole) -> Runnable[LanguageModelInput, Any]:
        # The current Claude models reject forced tool calls, so use native JSON outputs.
        return get_chat_model(model_role).with_structured_output(
            schema, method="json_schema", include_raw=True
        )

    chain = parser(role)
    if role == "reasoning":
        chain = chain.with_fallbacks([parser("fast")], exceptions_to_handle=FALLBACK_EXCEPTIONS)

    async def call(messages: Sequence[BaseMessage], config: RunnableConfig | None = None) -> T:
        prompt = list(messages)
        result = await chain.ainvoke(prompt, config)
        if result["parsed"] is None:
            problem = _describe(result["parsing_error"])
            logger.warning("repairing invalid %s output: %s", schema.__name__, problem)
            prompt += [
                AIMessage(content=_visible_output(result["raw"])),
                HumanMessage(
                    content="Your answer did not match the required schema. Return the complete "
                    f"corrected answer. Validation errors:\n{problem}"
                ),
            ]
            result = await chain.ainvoke(prompt, config)
            if result["parsed"] is None:
                raise ExtractionError(schema, result["parsing_error"])
        return cast(T, result["parsed"])

    return call


def with_tools(
    role: ModelRole, tools: Sequence[BaseTool]
) -> Runnable[LanguageModelInput, AIMessage]:
    """Return the role's model with tools bound, falling back on transport errors only."""
    primary = get_chat_model(role).bind_tools(tools)
    if role == "fast":
        return primary
    return primary.with_fallbacks(
        [get_chat_model("fast").bind_tools(tools)], exceptions_to_handle=FALLBACK_EXCEPTIONS
    )


def _describe(error: BaseException | None) -> str:
    return str(error)[:2000] if error else "no structured answer was returned"


def _visible_output(raw: AIMessage) -> str:
    """The answer as plain text: a replayed tool call would need a matching tool result."""
    if raw.tool_calls:
        return json.dumps([call["args"] for call in raw.tool_calls])
    return str(raw.text) or "(empty answer)"
