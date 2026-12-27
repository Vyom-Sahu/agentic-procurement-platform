"""One audit row per tool call, written to the server's own chain as audit_writer."""

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from typing import Any

from fastmcp.server.dependencies import get_http_headers

from procurement.audit.service import AuditEvent, AuditService
from procurement.mcp_servers.common.errors import ToolExecutionError

CALLER_HEADER = "x-caller"


class ToolAudit:
    def __init__(self, service: AuditService, chain_id: str) -> None:
        self._service = service
        self._chain_id = chain_id

    @asynccontextmanager
    async def call(self, tool: str, **details: Any) -> AsyncIterator[dict[str, Any]]:
        """Record the call when the block ends, including failures. Results go into the dict."""
        outcome: dict[str, Any] = {**details, "ok": False}
        try:
            yield outcome
            outcome["ok"] = True
        except ToolExecutionError as error:
            outcome["error_type"] = error.error_type
            raise
        except Exception as error:
            outcome["error_type"] = type(error).__name__
            raise
        finally:
            event = AuditEvent(
                actor_type="mcp",
                actor_id=get_http_headers(include={CALLER_HEADER}).get(CALLER_HEADER, "in-process"),
                event_type="tool_call",
                resource=tool,
                details=outcome,
            )
            await self._service.append(self._chain_id, event)
