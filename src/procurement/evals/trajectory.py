"""Checks that a run visited its nodes in the expected order.

Nodes started in the same graph step form a wave. The order of the waves matters, the order inside
a wave does not, because its nodes run in parallel.
"""

from collections.abc import Iterable, Mapping, Sequence
from typing import Any

from pydantic import BaseModel

from procurement.llm.fake import CANONICAL_SCENARIOS

_FULL_PLAN: tuple[frozenset[str], ...] = (
    frozenset({"intake"}),
    frozenset({"planner"}),
    frozenset({"extraction", "inventory"}),
    frozenset({"supplier_intel"}),
    frozenset({"pricing"}),
    frozenset({"policy_check"}),
    frozenset({"recommend"}),
    frozenset({"approval_gate"}),
)
# The scenarios vary prices, outages and model mistakes. All of them end up with the full plan:
# a planner that keeps failing is replaced by the default plan, which is the same.
_EXPECTED = dict.fromkeys(CANONICAL_SCENARIOS, _FULL_PLAN)


class TrajectoryResult(BaseModel):
    ok: bool
    expected: list[list[str]]
    actual: list[list[str]]
    # Index of the first wave that differs.
    first_mismatch: int | None


def expected_waves(scenario: str) -> list[frozenset[str]]:
    """The waves of a run up to its approval gate."""
    if scenario not in _EXPECTED:
        raise KeyError(f"no expected trajectory for scenario {scenario!r}")
    return list(_EXPECTED[scenario])


def check_trajectory(
    run_events: Iterable[Mapping[str, Any]], expected: Sequence[frozenset[str]]
) -> TrajectoryResult:
    """Compare timeline events (seq, node, event_type, payload) with the expected waves."""
    events = sorted(run_events, key=lambda event: event["seq"])
    wanted = list(expected)
    if any(event["payload"].get("status") == "completed" for event in events):
        wanted.append(frozenset({"finalize"}))
    actual = _waves(events)
    mismatch = next(
        (
            index
            for index in range(max(len(wanted), len(actual)))
            if wanted[index : index + 1] != actual[index : index + 1]
        ),
        None,
    )
    return TrajectoryResult(
        ok=mismatch is None,
        expected=[sorted(wave) for wave in wanted],
        actual=[sorted(wave) for wave in actual],
        first_mismatch=mismatch,
    )


def _waves(events: Iterable[Mapping[str, Any]]) -> list[frozenset[str]]:
    waves: list[set[str]] = []
    step: int | None = None
    resumed = False
    for event in events:
        if event["event_type"] == "resumed":
            resumed = True
            step = None
        if event["event_type"] != "node_started" or event["node"] == "router":
            continue
        node = event["node"]
        # The interrupted node runs again from its start when the decision arrives.
        repeated = resumed and node == "approval_gate" and waves[-1:] == [{node}]
        resumed = False
        if repeated:
            continue
        if event["payload"]["langgraph_step"] != step:
            waves.append(set())
            step = event["payload"]["langgraph_step"]
        waves[-1].add(node)
    return [frozenset(wave) for wave in waves]
