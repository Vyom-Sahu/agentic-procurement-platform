"""Access of the agents to the MCP servers.

Every tool handed to an agent is a WrappedTool: it sanitizes results, normalizes errors and is the
only way to reach a server. Agents see just the tools on their allowlist.
"""

import json
import logging
import time
from collections.abc import Awaitable, Callable, Iterator
from dataclasses import dataclass
from functools import lru_cache
from typing import Any

import anyio
import httpx
from langchain_core.runnables import RunnableConfig
from langchain_core.tools import BaseTool, ToolException
from langchain_mcp_adapters.client import MultiServerMCPClient
from mcp import McpError
from pydantic import Field, ValidationError

from procurement.config import Settings, get_settings
from procurement.reliability import RetryOutcome, call_with_retry
from procurement.schemas.domain import ToolErrorPayload
from procurement.tools.sanitize import frame, looks_like_injection, parse_json, strip_control

logger = logging.getLogger(__name__)

ALLOWLIST: dict[str, dict[str, tuple[str, ...]]] = {
    "extraction": {"documents": ("list_documents", "extract_quotation")},
    "inventory": {"erp-sql": ("get_schema_card", "run_select")},
    "supplier_intel": {
        "erp-sql": ("get_schema_card", "run_select", "supplier_performance"),
        "supplier-api": ("get_catalog", "get_delivery_estimate", "get_quote_status"),
    },
    # Pricing is pure computation.
    "pricing": {},
}
TOOL_LIST_TTL_S = 300
_ANY_ARGUMENTS = {"type": "object", "properties": {}, "additionalProperties": True}
_TRANSPORT_ERRORS = (
    httpx.HTTPError,
    McpError,
    OSError,
    anyio.BrokenResourceError,
    anyio.ClosedResourceError,
    anyio.EndOfStream,
)


class ToolCallError(ToolException):
    """A failed tool call with a machine-readable type; detail is the server's explanation."""

    def __init__(self, error_type: str, status: int | None = None, detail: str = "") -> None:
        super().__init__(f"{error_type}:{status}")
        self.error_type = error_type
        self.status = status
        self.detail = detail


@dataclass(frozen=True)
class WrappedToolResult:
    """text is for prompts: cleaned, capped and framed. payload is the full JSON, for code."""

    text: str
    payload: Any


class WrappedTool(BaseTool):
    # The server's tool is looked up per call, so a server that is down fails the call, not the
    # listing, and the call can be retried like any other.
    resolve: Callable[[], Awaitable[BaseTool]] = Field(exclude=True)

    def _run(self, *args: Any, **kwargs: Any) -> Any:
        raise NotImplementedError("MCP tools are asynchronous: use ainvoke")

    async def _arun(self, *, config: RunnableConfig, **arguments: Any) -> WrappedToolResult:
        try:
            inner = await self.resolve()
            # An empty list, not None: None would let the inner tool inherit our callbacks and
            # report every call twice.
            raw = await inner.ainvoke(arguments, config={**config, "callbacks": []})
        except ToolException as error:
            raise _typed_error(error) from error
        except Exception as error:
            if (transport := _transport_error(error)) is None:
                raise
            raise transport from error
        text = _as_text(raw)
        payload = parse_json(text)
        text = strip_control(text) if payload is None else json.dumps(payload, ensure_ascii=False)
        if looks_like_injection(text):
            logger.warning("tool %s returned text that looks like instructions", self.name)
        return WrappedToolResult(text=frame(self.name, text), payload=payload)


def _as_text(raw: Any) -> str:
    if isinstance(raw, str):
        return raw
    if isinstance(raw, list) and all(
        isinstance(block, dict) and block.get("type") == "text" for block in raw
    ):
        return "\n".join(block["text"] for block in raw)
    return json.dumps(raw, ensure_ascii=False, default=str)


def _typed_error(error: ToolException) -> ToolCallError:
    if isinstance(error, ToolCallError):
        return error
    try:
        payload = ToolErrorPayload.model_validate_json(str(error))
    except ValidationError:
        return ToolCallError("unknown", detail=strip_control(str(error)))
    return ToolCallError(payload.error_type, payload.status, strip_control(payload.message))


def _leaves(error: BaseException) -> Iterator[BaseException]:
    if isinstance(error, BaseExceptionGroup):
        for inner in error.exceptions:
            yield from _leaves(inner)
    else:
        yield error


def _transport_error(error: Exception) -> ToolCallError | None:
    causes = list(_leaves(error))
    if not all(isinstance(cause, _TRANSPORT_ERRORS) for cause in causes):
        return None
    status = next(
        (c.response.status_code for c in causes if isinstance(c, httpx.HTTPStatusError)), None
    )
    return ToolCallError("transport", status, type(causes[0]).__name__)


class McpToolLoader:
    """Lists the servers' tools per agent and caches the lists for a few minutes."""

    def __init__(self, settings: Settings) -> None:
        self._settings = settings
        self._cache: dict[tuple[str, str], tuple[float, dict[str, BaseTool]]] = {}

    async def agent_tools(self, agent: str) -> list[BaseTool]:
        return [
            tool
            for server, names in ALLOWLIST[agent].items()
            for tool in await self._server_tools(agent, server, names)
        ]

    async def _server_tools(
        self, agent: str, server: str, names: tuple[str, ...]
    ) -> list[BaseTool]:
        try:
            available = await self._list(agent, server)
        except Exception as error:
            if _transport_error(error) is None:
                raise
            logger.warning("MCP server %s is unreachable, its tools will fail", server)
            return [self._wrap(agent, server, name, None) for name in names]
        for name in names:
            if name not in available:
                logger.warning("MCP server %s has no tool %s", server, name)
        return [
            self._wrap(agent, server, name, available[name]) for name in names if name in available
        ]

    def _wrap(self, agent: str, server: str, name: str, listed: BaseTool | None) -> WrappedTool:
        async def resolve() -> BaseTool:
            tools = await self._list(agent, server)
            if name not in tools:
                raise ToolCallError("not_found", detail=f"{server} has no tool {name}")
            return tools[name]

        return WrappedTool(
            name=name,
            description=listed.description if listed else name,
            args_schema=(listed.args_schema if listed else None) or _ANY_ARGUMENTS,
            resolve=resolve,
        )

    async def _list(self, agent: str, server: str) -> dict[str, BaseTool]:
        expires, tools = self._cache.get((agent, server), (0.0, {}))
        if time.monotonic() >= expires:
            client = MultiServerMCPClient(
                {server: self._connection(agent, server)},  # type: ignore[dict-item]
                handle_tool_errors=False,
            )
            tools = {tool.name: tool for tool in await client.get_tools()}
            self._cache[agent, server] = (time.monotonic() + TOOL_LIST_TTL_S, tools)
        return tools

    def _connection(self, agent: str, server: str) -> dict[str, Any]:
        url, token = {
            "erp-sql": (self._settings.mcp_erp_url, "mcp_erp_token"),
            "documents": (self._settings.mcp_docs_url, "mcp_docs_token"),
            "supplier-api": (self._settings.mcp_supplier_url, "mcp_supplier_token"),
        }[server]
        headers = {"Authorization": f"Bearer {self._settings.require(token)}", "X-Caller": agent}
        return {"transport": "streamable_http", "url": url, "headers": headers}


@lru_cache(maxsize=1)
def get_loader() -> McpToolLoader:
    return McpToolLoader(get_settings())


async def get_agent_tools(agent: str) -> list[BaseTool]:
    """Return the wrapped tools an agent may use."""
    return await get_loader().agent_tools(agent)


async def invoke_with_retry(
    tool: BaseTool, args: dict[str, Any], config: RunnableConfig
) -> RetryOutcome[WrappedToolResult]:
    """Call a tool with bounded retries; every attempt carries its number in the run metadata."""
    attempt = 0

    async def call() -> WrappedToolResult:
        nonlocal attempt
        attempt += 1
        metadata = {**config.get("metadata", {}), "retry_attempt": attempt}
        result: WrappedToolResult = await tool.ainvoke(args, {**config, "metadata": metadata})
        return result

    return await call_with_retry(call)
