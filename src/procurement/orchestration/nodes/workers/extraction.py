"""Quotation extraction: reads every uploaded quotation through the documents server.

One unreadable file does not fail the run. The task fails only when no quotation was extracted.
"""

import asyncio
from typing import Any

from langchain_core.runnables import RunnableConfig
from langchain_core.tools import BaseTool
from pydantic import BaseModel, ValidationError

from procurement.orchestration.nodes.workers.common import error_type, tools_by_name
from procurement.orchestration.state import WorkerTaskState
from procurement.schemas.domain import LLMUsage, Quotation
from procurement.schemas.planning import AgentResult, NodeError
from procurement.tools.mcp_client import invoke_with_retry

PARALLEL_DOCUMENTS = 4


class ExtractedDocument(BaseModel):
    """The payload of extract_quotation."""

    quotation: Quotation
    usage: LLMUsage


async def extraction(state: WorkerTaskState, config: RunnableConfig) -> dict[str, Any]:
    tools = await tools_by_name("extraction")
    listing = await invoke_with_retry(
        tools["list_documents"], {"request_id": str(state["request"].id)}, config
    )
    if listing.value is None:
        return _failed(state, error_type(listing), [f"attempts={listing.attempts}"])

    slots = asyncio.Semaphore(PARALLEL_DOCUMENTS)

    async def read(document_id: str) -> tuple[ExtractedDocument | None, list[str]]:
        async with slots:
            return await _extract(tools["extract_quotation"], document_id, config)

    document_ids = [row["document_id"] for row in listing.value.payload["documents"]]
    outcomes = await asyncio.gather(*(read(document_id) for document_id in document_ids))
    warnings = [warning for _, notes in outcomes for warning in notes]
    documents = [document for document, _ in outcomes if document is not None]
    if not documents:
        return _failed(state, "no_quotes_extracted", warnings)

    quotes = [document.quotation for document in documents]
    task = state["task"]
    result = AgentResult(
        task_id=task.task_id,
        agent=task.agent,
        ok=True,
        output=quotes,
        citations=[str(quote.document_id) for quote in quotes],
        warnings=warnings,
        usage=[document.usage for document in documents],
    )
    return {"task_results": {task.task_id: result}, "quotes": quotes}


async def _extract(
    tool: BaseTool, document_id: str, config: RunnableConfig
) -> tuple[ExtractedDocument | None, list[str]]:
    """Return the document, or None when it is skipped, and the warnings about it."""
    outcome = await invoke_with_retry(tool, {"document_id": document_id}, config)
    if outcome.value is None:
        reason = error_type(outcome)
    else:
        try:
            document = ExtractedDocument.model_validate(outcome.value.payload)
        except ValidationError:
            reason = "extraction_failed"
        else:
            found = document.quotation.validation_warnings
            return document, [f"quote:{document_id}:{warning}" for warning in found]
    return None, [f"quote:{document_id}:skipped:{reason}", f"attempts={outcome.attempts}"]


def _failed(state: WorkerTaskState, reason: str, warnings: list[str]) -> dict[str, Any]:
    task = state["task"]
    result = AgentResult(
        task_id=task.task_id, agent=task.agent, ok=False, error=reason, warnings=warnings
    )
    return {
        "task_results": {task.task_id: result},
        "quotes": [],
        "errors": [NodeError(node="extraction", error_type=reason)],
    }
