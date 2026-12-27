from collections import Counter
from functools import wraps
from typing import Any

import pytest
from conftest import request_view
from graph_helpers import run_config, start_state
from langchain_core.callbacks import AsyncCallbackHandler
from langgraph.types import Command, Send

from procurement.orchestration import graph as graph_module
from procurement.orchestration.graph import build_graph
from procurement.orchestration.nodes.supervisor import (
    DEFAULT_PLAN,
    PlannedTask,
    PlanningError,
    router,
    validate_plan,
)
from procurement.orchestration.persistence import Persistence
from procurement.orchestration.ports import ns
from procurement.orchestration.state import WORKER_STATE_KEYS, ProcurementState, WorkerTaskState
from procurement.schemas.planning import AgentResult, TaskSpec

ALL_TASKS = {"t1", "t2", "t3", "t4"}


class ModelCalls(AsyncCallbackHandler):
    """Counts model calls per node and keeps the prompts."""

    def __init__(self) -> None:
        self.count: Counter[str] = Counter()
        self.prompts: dict[str, str] = {}

    async def on_chat_model_start(
        self, serialized: Any, messages: Any, *, metadata: Any = None, **kwargs: Any
    ) -> None:
        node = metadata["langgraph_node"]
        self.count[node] += 1
        self.prompts[node] = "\n".join(str(message.content) for message in messages[0])


@pytest.fixture(autouse=True)
def fixed_workers(monkeypatch: pytest.MonkeyPatch) -> None:
    """These tests are about planning and routing, so the workers only report success."""

    def worker(state: WorkerTaskState) -> dict[str, Any]:
        task = state["task"]
        result = AgentResult(task_id=task.task_id, agent=task.agent, ok=True)
        return {"task_results": {task.task_id: result}}

    def last_node(state: ProcurementState) -> dict[str, Any]:
        return {}

    monkeypatch.setattr(graph_module, "WORKERS", dict.fromkeys(graph_module.WORKERS, worker))
    monkeypatch.setattr(graph_module, "policy_check", last_node)


@pytest.fixture
def waves(monkeypatch: pytest.MonkeyPatch) -> list[list[str]]:
    """Agents sent out by each router call."""
    captured: list[list[str]] = []

    @wraps(router)
    def recording(state: ProcurementState) -> Command[Any]:
        command = router(state)
        if isinstance(command.goto, list):
            assert all(isinstance(target, Send) for target in command.goto)
            captured.append([target.node for target in command.goto])  # type: ignore[union-attr]
        return command

    monkeypatch.setattr(graph_module, "router", recording)
    return captured


async def test_demo_plan_runs_in_waves(persistence: Persistence, waves: list[list[str]]) -> None:
    graph = build_graph(persistence.checkpointer, persistence.store)
    state = await graph.ainvoke(start_state(), run_config())
    assert waves == [["extraction", "inventory"], ["supplier_intel"], ["pricing"]]
    assert set(state["task_results"]) == ALL_TASKS
    assert state["iteration_count"] == 4
    assert (state["failure"], state["errors"], state["run_warnings"]) == (None, [], [])


async def test_invalid_plan_is_corrected_once_then_replaced(
    persistence: Persistence, waves: list[list[str]]
) -> None:
    calls = ModelCalls()
    graph = build_graph(persistence.checkpointer, persistence.store)
    state = await graph.ainvoke(start_state(), run_config("invalid-plan", callbacks=[calls]))
    assert calls.count["planner"] == 2
    assert "supplier_intel must depend on extraction" in calls.prompts["planner"]
    assert state["plan"] == DEFAULT_PLAN
    assert state["run_warnings"] == ["planner_fallback"]
    assert set(state["task_results"]) == ALL_TASKS
    assert state["failure"] is None


async def test_intake_sees_the_requesters_earlier_notes(persistence: Persistence) -> None:
    request = request_view()
    namespace = ns("requester-prefs", request.requester_id)
    await persistence.store.aput(namespace, "run-1", {"text": "prefers short delivery times"})
    calls = ModelCalls()
    graph = build_graph(persistence.checkpointer, persistence.store)
    try:
        await graph.ainvoke(start_state(request), run_config(callbacks=[calls]))
    finally:
        await persistence.store.adelete(namespace, "run-1")
    assert '<tool_result name="memory">\nprefers short delivery' in calls.prompts["intake"]
    assert "Uploaded quotations: 4" in calls.prompts["planner"]


def plan(*tasks: tuple[str, str, list[str]]) -> list[PlannedTask]:
    return [PlannedTask(task_id=i, agent=agent, depends_on=needs) for i, agent, needs in tasks]


def test_default_plan_is_valid() -> None:
    assert validate_plan(DEFAULT_PLAN) == DEFAULT_PLAN
    minimal = plan(("t1", "extraction", []), ("t2", "pricing", ["t1"]))
    assert [task.agent for task in validate_plan(minimal)] == ["extraction", "pricing"]


E, P = ("t1", "extraction", []), ("t9", "pricing", ["t1"])


@pytest.mark.parametrize(
    ("tasks", "problem"),
    [
        ([E, ("t2", "supplier_intel", []), ("t3", "pricing", ["t1", "t2"])], "must depend on ext"),
        ([E, ("t2", "extraction", []), P], "more than one extraction"),
        ([E], "no pricing task"),
        ([("t1", "inventory", []), P], "no extraction task"),
        ([], "no extraction task"),
        ([E, ("t2", "shell", []), P], "unknown agent 'shell'"),
        ([E, ("t9", "pricing", ["t1", "t7"])], "unknown task t7"),
        ([E, ("t2", "inventory", []), P], "pricing must depend on inventory"),
        ([E, ("t2", "supplier_intel", ["t1"]), P], "pricing must depend on supplier_intel"),
        ([("t1", "extraction", ["t9"]), P], "cycle"),
        ([("one", "extraction", []), ("t9", "pricing", ["one"])], "not of the form"),
        ([E, ("t1", "pricing", ["t1"])], "used twice"),
    ],
)
def test_invalid_plans(tasks: list[tuple[str, str, list[str]]], problem: str) -> None:
    with pytest.raises(PlanningError, match=problem):
        validate_plan(plan(*tasks))


def test_loop_guard_stops_the_thirteenth_iteration() -> None:
    state: ProcurementState = {**start_state(), "plan": DEFAULT_PLAN}
    for _ in range(12):
        command = router(state)
        assert isinstance(command.goto, list)
        assert isinstance(command.update, dict)
        state["iteration_count"] = command.update["iteration_count"]
    command = router(state)
    assert command.goto == "error_handler"
    assert isinstance(command.update, dict)
    assert command.update["iteration_count"] == 13
    assert [error.reason for error in command.update["errors"]] == ["router:loop_guard"]


def test_deadlock_is_an_error() -> None:
    stuck = [TaskSpec(task_id="t1", agent="extraction", depends_on=["t2"])]
    command = router({**start_state(), "plan": stuck})
    assert command.goto == "error_handler"
    assert isinstance(command.update, dict)
    assert [error.reason for error in command.update["errors"]] == ["router:plan_deadlock"]


def test_failed_task_goes_to_the_error_handler() -> None:
    failed = AgentResult(task_id="t1", agent="extraction", ok=False, error="no_quotes_extracted")
    command = router({**start_state(), "plan": DEFAULT_PLAN, "task_results": {"t1": failed}})
    assert command.goto == "error_handler"


def test_workers_receive_only_their_context() -> None:
    command = router({**start_state(), "plan": DEFAULT_PLAN})
    assert isinstance(command.goto, list)
    for target in command.goto:
        assert isinstance(target, Send)
        assert set(target.arg) <= {"task", *WORKER_STATE_KEYS}
        assert target.arg["task"].agent == target.node
