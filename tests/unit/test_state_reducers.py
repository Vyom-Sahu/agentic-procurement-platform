from typing import get_type_hints
from uuid import UUID, uuid4

import pytest
from pydantic import ValidationError

from procurement.orchestration.ports import ns
from procurement.orchestration.state import (
    WORKER_STATE_KEYS,
    DuplicateTaskResult,
    ProcurementState,
    WorkerTaskState,
    merge_dict_reducer,
)
from procurement.schemas.planning import AgentResult, NodeError, TaskSpec


def result(task_id: str) -> AgentResult:
    return AgentResult(task_id=task_id, agent="inventory", ok=True)


def test_merge_keeps_both_sides_and_does_not_mutate() -> None:
    left, right = {"t1": result("t1")}, {"t2": result("t2")}
    assert merge_dict_reducer(left, right) == {**left, **right}
    assert (list(left), list(right)) == (["t1"], ["t2"])


def test_merge_refuses_a_second_result_for_a_task() -> None:
    with pytest.raises(DuplicateTaskResult, match="t1"):
        merge_dict_reducer({"t1": result("t1")}, {"t1": result("t1")})


def test_worker_input_is_the_task_plus_the_listed_state_keys() -> None:
    worker, state = get_type_hints(WorkerTaskState), get_type_hints(ProcurementState)
    assert set(worker) == {"task", *WORKER_STATE_KEYS}
    assert all(worker[key] == state[key] for key in WORKER_STATE_KEYS)


def test_planning_contracts() -> None:
    assert NodeError(node="router", error_type="loop_guard").reason == "router:loop_guard"
    with pytest.raises(ValidationError):
        TaskSpec(task_id="task-1", agent="pricing")
    with pytest.raises(ValidationError):
        TaskSpec.model_validate({"task_id": "t1", "agent": "shell"})


def test_namespaces_are_strings() -> None:
    user = UUID(int=1)
    assert ns("supplier-notes", 4) == ("supplier-notes", "4")
    assert ns("requester-prefs", user) == ("requester-prefs", str(user))
    assert all(isinstance(part, str) for part in ns("a", uuid4(), 3))
