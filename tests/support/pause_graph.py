"""A minimal graph with an approval pause: a -> gate (interrupt) -> b."""

from typing import Any, TypedDict

from langgraph.checkpoint.base import BaseCheckpointSaver
from langgraph.graph import END, START, StateGraph
from langgraph.graph.state import CompiledStateGraph
from langgraph.types import interrupt


class PauseState(TypedDict, total=False):
    request_id: str
    decision: dict[str, Any]
    visited: str


def build_pause_graph(
    checkpointer: BaseCheckpointSaver[Any],
) -> CompiledStateGraph[Any, Any, Any, Any]:
    builder = StateGraph(PauseState)
    builder.add_node("a", lambda state: {"visited": "a"})
    builder.add_node("gate", lambda state: {"decision": interrupt({"q": "approve?"})})
    builder.add_node("b", lambda state: {"visited": "b"})
    builder.add_edge(START, "a")
    builder.add_edge("a", "gate")
    builder.add_edge("gate", "b")
    builder.add_edge("b", END)
    return builder.compile(checkpointer=checkpointer)
