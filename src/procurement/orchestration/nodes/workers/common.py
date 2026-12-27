"""Helpers shared by the worker agents."""

from typing import Any

from langchain_core.tools import BaseTool

from procurement.reliability import RetryOutcome
from procurement.tools.mcp_client import get_agent_tools


async def tools_by_name(agent: str) -> dict[str, BaseTool]:
    return {tool.name: tool for tool in await get_agent_tools(agent)}


def error_type(outcome: RetryOutcome[Any]) -> str:
    return str(getattr(outcome.error, "error_type", "unknown"))
