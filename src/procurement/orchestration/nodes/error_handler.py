"""The single exit of a run that cannot continue. The runner turns failure into the run status."""

from procurement.orchestration.state import ProcurementState
from procurement.schemas.planning import NodeError


def error_handler(state: ProcurementState) -> dict[str, NodeError]:
    # Every route into this node has just appended the reason.
    return {"failure": state["errors"][-1]}
