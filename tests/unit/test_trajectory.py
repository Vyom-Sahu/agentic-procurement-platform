from typing import Any

import pytest

from procurement.evals.trajectory import check_trajectory, expected_waves
from procurement.llm.fake import CANONICAL_SCENARIOS

NODES = [
    ("intake", 1),
    ("planner", 2),
    ("router", 3),
    ("inventory", 4),
    ("extraction", 4),
    ("router", 5),
    ("supplier_intel", 6),
    ("router", 7),
    ("pricing", 8),
    ("router", 9),
    ("policy_check", 10),
    ("recommend", 11),
    ("approval_gate", 12),
]
DEMO = expected_waves("demo")


def timeline(*entries: Any) -> list[dict[str, Any]]:
    """Entries are (node, step) for a started node, or the name of another event."""
    events = []
    for seq, entry in enumerate(entries, start=1):
        node, step = entry if isinstance(entry, tuple) else (None, None)
        payload = {"langgraph_step": step} if node else {"status": entry}
        event_type = "node_started" if node else entry
        events.append({"seq": seq, "node": node, "event_type": event_type, "payload": payload})
    return events


def test_every_step_is_a_wave_and_parallel_nodes_share_one() -> None:
    result = check_trajectory(timeline(*NODES), DEMO)
    assert result.ok, result
    assert result.actual[:3] == [["intake"], ["planner"], ["extraction", "inventory"]]
    assert result.actual[-3:] == [["policy_check"], ["recommend"], ["approval_gate"]]


@pytest.mark.parametrize("step", [12, 13])
def test_resumed_gate_counts_once(step: int) -> None:
    events = timeline(*NODES, "resumed", ("approval_gate", step), ("finalize", 14), "completed")
    result = check_trajectory(events, DEMO)
    assert result.ok, result
    assert result.expected[-1] == ["finalize"]


def test_gate_visited_twice_without_a_resume_is_wrong() -> None:
    assert check_trajectory(timeline(*NODES, ("approval_gate", 13)), DEMO).first_mismatch == 8


def test_events_are_ordered_by_seq() -> None:
    assert check_trajectory(reversed(timeline(*NODES)), DEMO).ok


def test_missing_and_misplaced_waves_are_reported() -> None:
    result = check_trajectory(timeline(*NODES[:6]), DEMO)
    assert (result.ok, result.first_mismatch) == (False, 3)
    # Intake and planner in one step are not two waves.
    merged = [("planner", 1) if node == ("planner", 2) else node for node in NODES]
    assert check_trajectory(timeline(*merged), DEMO).first_mismatch == 0


def test_every_scenario_has_an_expectation() -> None:
    assert all(expected_waves(scenario) for scenario in CANONICAL_SCENARIOS)
    with pytest.raises(KeyError, match="no-such-scenario"):
        expected_waves("no-such-scenario")
