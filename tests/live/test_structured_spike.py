"""Opt-in: one real structured-output round trip per model role."""

import pytest
from langchain_core.messages import HumanMessage
from pydantic import BaseModel, Field

from procurement.llm.factory import structured
from procurement.llm.fake import ModelRole


class PlannedTask(BaseModel):
    task_id: str = Field(pattern=r"^t\d+$")
    agent: str
    depends_on: list[str]


class Plan(BaseModel):
    tasks: list[PlannedTask]


@pytest.mark.live
@pytest.mark.parametrize("role", ["reasoning", "fast"])
async def test_structured_round_trip(role: ModelRole) -> None:
    prompt = "Plan two tasks: t1 for agent extraction, then t2 for agent pricing depending on t1."
    plan = await structured(role, Plan)([HumanMessage(content=prompt)])
    assert [task.task_id for task in plan.tasks] == ["t1", "t2"]
    assert plan.tasks[1].depends_on == ["t1"]
