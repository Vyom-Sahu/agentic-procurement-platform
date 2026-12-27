"""Typed tool errors, returned to the client as isError results with a JSON body."""

from fastmcp.exceptions import ToolError

from procurement.schemas.domain import ToolErrorPayload


class ToolExecutionError(ToolError):
    def __init__(self, error_type: str, message: str, status: int | None = None) -> None:
        self.payload = ToolErrorPayload(error_type=error_type, status=status, message=message)
        super().__init__(self.payload.model_dump_json())

    @property
    def error_type(self) -> str:
        return self.payload.error_type

    @property
    def status(self) -> int | None:
        return self.payload.status
