"""Timeline of a run: which node, tool and model did what, for how long and with how many tokens.

This belongs to the runner, not to the graph. One observer accompanies one stream and is the only
writer of run_events while the stream holds the run's lock, so it can number the events itself.
"""

import asyncio
import json
import logging
import time
from dataclasses import dataclass
from typing import Any
from uuid import UUID

from langchain_core.callbacks import AsyncCallbackHandler, BaseCallbackHandler
from langchain_core.messages import BaseMessage
from langchain_core.outputs import ChatGeneration, LLMResult
from sqlalchemy import func, insert, select, update
from sqlalchemy.ext.asyncio import AsyncEngine

from procurement.db.models import Run, RunEvent
from procurement.schemas.planning import AgentResult
from procurement.tools.sanitize import strip_control

logger = logging.getLogger(__name__)

MAX_PAYLOAD_BYTES = 4096


@dataclass(frozen=True)
class _Event:
    seq: int
    node: str | None
    event_type: str
    payload: dict[str, Any]


class RunEventObserver:
    """Numbers events when they happen and writes them in that order in the background."""

    def __init__(self, engine: AsyncEngine, run_id: UUID, last_seq: int) -> None:
        self._engine = engine
        self._run_id = run_id
        self._seq = last_seq
        self._dropped = 0
        self._handler = RunEventCallbackHandler(self)
        self._queue: asyncio.Queue[_Event | None] = asyncio.Queue()
        self._writer = asyncio.create_task(self._write_all())

    @classmethod
    async def open(cls, engine: AsyncEngine, run_id: UUID) -> "RunEventObserver":
        async with engine.connect() as connection:
            last_seq = await connection.scalar(
                select(func.coalesce(func.max(RunEvent.seq), 0)).where(RunEvent.run_id == run_id)
            )
        return cls(engine, run_id, last_seq or 0)

    def emit(self, event_type: str, node: str | None, payload: dict[str, Any]) -> None:
        # Nothing may be awaited between taking the number and queueing the event.
        self._seq += 1
        self._queue.put_nowait(_Event(self._seq, node, event_type, _capped(payload)))

    def callbacks(self) -> list[BaseCallbackHandler]:
        return [self._handler]

    def on_update(self, update: dict[str, Any]) -> None:
        for node, changes in update.items():
            # Entries such as __interrupt__ are not nodes.
            if node.startswith("__"):
                continue
            for usage in _tool_usage(changes):
                self.emit("llm_call", node, usage)
            self.emit("node_finished", node, {"duration_ms": self._handler.node_duration(node)})

    def on_status(self, status: str) -> None:
        if status == "awaiting_approval":
            self.emit("interrupted", None, {"status": status})
        else:
            self.emit("status_changed", None, {"status": status})

    def on_resumed(self) -> None:
        self.emit("resumed", None, {})

    async def aclose(self) -> None:
        """Wait until every event is written, and record how many could not be."""
        self._queue.put_nowait(None)
        await self._writer
        if not self._dropped:
            return
        try:
            async with self._engine.begin() as connection:
                await connection.execute(
                    update(Run)
                    .where(Run.id == self._run_id)
                    .values(events_dropped=Run.events_dropped + self._dropped)
                )
        except Exception:
            logger.exception("run %s: could not record %d lost events", self._run_id, self._dropped)

    async def _write_all(self) -> None:
        while (event := await self._queue.get()) is not None:
            try:
                await self._write_with_retry(event)
            except Exception:
                self._dropped += 1
                logger.exception("run %s: lost event %s", self._run_id, event.event_type)

    async def _write_with_retry(self, event: _Event) -> None:
        try:
            await self._write(event)
        except Exception as error:
            logger.warning("run %s: writing an event again after %r", self._run_id, error)
            await self._write(event)

    async def _write(self, event: _Event) -> None:
        async with self._engine.begin() as connection:
            await connection.execute(
                insert(RunEvent).values(
                    run_id=self._run_id,
                    seq=event.seq,
                    node=event.node,
                    event_type=event.event_type,
                    payload=event.payload,
                )
            )


class RunEventCallbackHandler(AsyncCallbackHandler):
    """Turns LangChain callbacks into events. The callback run_id pairs starts with ends."""

    def __init__(self, observer: RunEventObserver) -> None:
        self._observer = observer
        self._graph_run_id: UUID | None = None
        self._nodes: dict[UUID, tuple[str, float]] = {}
        self._durations: dict[str, float] = {}
        self._tools: dict[UUID, tuple[str | None, dict[str, Any], float]] = {}
        self._models: dict[UUID, tuple[str | None, dict[str, Any], float]] = {}

    def node_duration(self, node: str) -> float | None:
        return self._durations.get(node)

    async def on_chain_start(
        self,
        serialized: dict[str, Any],
        inputs: dict[str, Any],
        *,
        run_id: UUID,
        parent_run_id: UUID | None = None,
        tags: list[str] | None = None,
        metadata: dict[str, Any] | None = None,
        **kwargs: Any,
    ) -> None:
        if parent_run_id is None:
            self._graph_run_id = run_id
        node = (metadata or {}).get("langgraph_node")
        # Chains inside a node carry its metadata too; only direct children of the graph are nodes.
        if node and parent_run_id == self._graph_run_id:
            self._nodes[run_id] = (node, time.perf_counter())
            step = (metadata or {}).get("langgraph_step")
            self._observer.emit("node_started", node, {"langgraph_step": step})

    async def on_chain_end(self, outputs: Any, *, run_id: UUID, **kwargs: Any) -> None:
        self._end_node(run_id)

    async def on_chain_error(self, error: BaseException, *, run_id: UUID, **kwargs: Any) -> None:
        self._end_node(run_id)

    def _end_node(self, run_id: UUID) -> None:
        if started := self._nodes.pop(run_id, None):
            self._durations[started[0]] = _elapsed_ms(started[1])

    async def on_tool_start(
        self,
        serialized: dict[str, Any],
        input_str: str,
        *,
        run_id: UUID,
        parent_run_id: UUID | None = None,
        tags: list[str] | None = None,
        metadata: dict[str, Any] | None = None,
        inputs: dict[str, Any] | None = None,
        **kwargs: Any,
    ) -> None:
        metadata = metadata or {}
        call = {"tool": serialized.get("name"), "attempt": metadata.get("retry_attempt")}
        self._tools[run_id] = (metadata.get("langgraph_node"), call, time.perf_counter())

    async def on_tool_end(self, output: Any, *, run_id: UUID, **kwargs: Any) -> None:
        self._end_tool(run_id, None)

    async def on_tool_error(self, error: BaseException, *, run_id: UUID, **kwargs: Any) -> None:
        self._end_tool(run_id, error)

    def _end_tool(self, run_id: UUID, error: BaseException | None) -> None:
        if not (started := self._tools.pop(run_id, None)):
            return
        node, call, start = started
        error_type = getattr(error, "error_type", type(error).__name__) if error else None
        self._observer.emit(
            "tool_called",
            node,
            {
                **call,
                "duration_ms": _elapsed_ms(start),
                "ok": error is None,
                "error_type": error_type,
            },
        )

    async def on_chat_model_start(
        self,
        serialized: dict[str, Any],
        messages: list[list[BaseMessage]],
        *,
        run_id: UUID,
        parent_run_id: UUID | None = None,
        tags: list[str] | None = None,
        metadata: dict[str, Any] | None = None,
        **kwargs: Any,
    ) -> None:
        metadata = metadata or {}
        # The configured name, which the price list uses; responses may carry a dated name.
        call = {"model": metadata.get("ls_model_name"), "provider": metadata.get("ls_provider")}
        self._models[run_id] = (metadata.get("langgraph_node"), call, time.perf_counter())

    async def on_llm_end(self, response: LLMResult, *, run_id: UUID, **kwargs: Any) -> None:
        if not (started := self._models.pop(run_id, None)):
            return
        node, call, start = started
        input_tokens = output_tokens = 0
        for generation in (entry for group in response.generations for entry in group):
            if isinstance(generation, ChatGeneration):
                message = generation.message
                usage = getattr(message, "usage_metadata", None) or {}
                input_tokens += usage.get("input_tokens", 0)
                output_tokens += usage.get("output_tokens", 0)
                provider = message.response_metadata.get("model_provider")
                call["provider"] = provider or call["provider"]
        self._observer.emit(
            "llm_call",
            node,
            {
                **call,
                "input_tokens": input_tokens,
                "output_tokens": output_tokens,
                "duration_ms": _elapsed_ms(start),
                "source": "graph",
                "cache_hit": False,
            },
        )

    async def on_llm_error(self, error: BaseException, *, run_id: UUID, **kwargs: Any) -> None:
        self._models.pop(run_id, None)


def _elapsed_ms(start: float) -> float:
    return round((time.perf_counter() - start) * 1000, 1)


def _tool_usage(changes: Any) -> list[dict[str, Any]]:
    """Model usage inside the documents server, which arrives with the tool results."""
    updates = changes if isinstance(changes, list) else [changes]
    results = [
        result
        for change in updates
        if isinstance(change, dict)
        for result in change.get("task_results", {}).values()
        if isinstance(result, AgentResult)
    ]
    return [usage.model_dump(mode="json") for result in results for usage in result.usage]


def _capped(payload: dict[str, Any]) -> dict[str, Any]:
    cleaned: dict[str, Any] = strip_control(payload)
    size = len(json.dumps(cleaned, ensure_ascii=False, default=str).encode())
    return cleaned if size <= MAX_PAYLOAD_BYTES else {"truncated": True, "size_bytes": size}
