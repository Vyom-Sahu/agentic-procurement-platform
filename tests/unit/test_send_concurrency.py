"""Proof that results of nodes running in parallel through Send are merged, none lost."""

import asyncio
from typing import Any

import pytest
from langchain_core.runnables import RunnableConfig
from langgraph.checkpoint.memory import InMemorySaver
from langgraph.graph import END, START, StateGraph
from langgraph.types import Send

from procurement.orchestration.state import (
    DuplicateTaskResult,
    ProcurementState,
    WorkerTaskState,
)
from procurement.schemas.planning import AgentResult, NodeError, TaskSpec


async def run(first: str, second: str) -> dict[str, Any]:
    running = asyncio.Barrier(2)

    async def worker(state: WorkerTaskState, config: RunnableConfig) -> dict[str, Any]:
        # Passes only when both workers are active at the same time.
        async with asyncio.timeout(5):
            await running.wait()
        task = state["task"]
        return {
            "task_results": {
                task.task_id: AgentResult(task_id=task.task_id, agent=task.agent, ok=True)
            },
            "errors": [NodeError(node=task.agent, error_type="note")],
        }

    def route(state: ProcurementState) -> list[Send]:
        return [
            Send("inventory", {"task": TaskSpec(task_id=first, agent="inventory")}),
            Send("supplier_intel", {"task": TaskSpec(task_id=second, agent="supplier_intel")}),
        ]

    builder = StateGraph(ProcurementState)
    for name in ("inventory", "supplier_intel"):
        builder.add_node(name, worker, input_schema=WorkerTaskState)
        builder.add_edge(name, END)
    builder.add_conditional_edges(START, route, ["inventory", "supplier_intel"])
    graph = builder.compile(checkpointer=InMemorySaver())
    result: dict[str, Any] = await graph.ainvoke(
        {"iteration_count": 0, "failure": None, "errors": [], "run_warnings": []},
        {"configurable": {"thread_id": "1"}},
    )
    return result


async def test_parallel_results_are_all_kept() -> None:
    state = await run("t1", "t2")
    assert {key: value.agent for key, value in state["task_results"].items()} == {
        "t1": "inventory",
        "t2": "supplier_intel",
    }
    assert sorted(error.reason for error in state["errors"]) == [
        "inventory:note",
        "supplier_intel:note",
    ]


async def test_two_results_for_one_task_are_refused() -> None:
    with pytest.raises(DuplicateTaskResult):
        await run("t1", "t1")
