"""documents MCP server: extraction of uploaded quotations, cached by file content.

The cache holds only what was read off the document. Supplier, identifiers and warnings are
recomputed from this upload's own row on every call.
"""

import asyncio
import hashlib
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any
from uuid import UUID

from fastmcp import FastMCP
from pydantic import ValidationError
from sqlalchemy import RowMapping, text
from sqlalchemy.ext.asyncio import AsyncEngine

from procurement.audit.service import AuditService
from procurement.config import Settings, get_settings
from procurement.db.base import create_engine
from procurement.mcp_servers.common.audit import ToolAudit
from procurement.mcp_servers.common.errors import ToolExecutionError
from procurement.mcp_servers.common.http import add_health_route, serve
from procurement.mcp_servers.documents.extraction import Extraction, Extractor, get_extractor
from procurement.mcp_servers.documents.validation import validation_warnings
from procurement.quotations.storage import storage_path
from procurement.schemas.domain import ExtractedQuotation, LLMUsage, Quotation

_LIST = text("""
    SELECT id AS document_id, supplier_id, file_hash, page_count, original_filename
    FROM app.quotation_documents WHERE request_id = :request_id ORDER BY created_at, id
""")
_DOCUMENT = text("""
    SELECT d.id, d.request_id, d.supplier_id, d.file_hash, s.name AS supplier_name
    FROM app.quotation_documents d JOIN erp.suppliers s ON s.id = d.supplier_id
    WHERE d.id = :document_id
""")
_CACHED = text("""
    SELECT CAST(extracted AS text) FROM erp.quotation_extracts
    WHERE file_hash = :file_hash AND extractor = :extractor
""")
_STORE = text("""
    INSERT INTO erp.quotation_extracts
        (file_hash, extractor, extracted, input_tokens, output_tokens)
    VALUES (:file_hash, :extractor, CAST(CAST(:extracted AS text) AS jsonb),
            :input_tokens, :output_tokens)
    ON CONFLICT (file_hash, extractor) DO UPDATE
        SET extracted = excluded.extracted, input_tokens = excluded.input_tokens,
            output_tokens = excluded.output_tokens, extracted_at = now()
""")


class QuotationReader:
    def __init__(self, engine: AsyncEngine, store: Path, extractor: Extractor) -> None:
        self._engine = engine
        self._store = store
        self._extractor = extractor

    async def list_documents(self, request_id: UUID) -> list[dict[str, Any]]:
        async with self._engine.connect() as connection:
            rows = await connection.execute(_LIST, {"request_id": request_id})
            return [{**row, "document_id": str(row["document_id"])} for row in rows.mappings()]

    async def extract(self, document_id: UUID) -> tuple[Quotation, LLMUsage]:
        async with self._engine.connect() as connection:
            result = await connection.execute(_DOCUMENT, {"document_id": document_id})
            row = result.mappings().first()
        if row is None:
            raise ToolExecutionError("not_found", f"no quotation document {document_id}")
        pdf = await asyncio.to_thread(self._read_verified, row)
        cached = await self._cached(row["file_hash"])
        if cached is None:
            extraction = await self._extractor.extract(pdf, row["file_hash"])
            await self._remember(row["file_hash"], extraction)
        else:
            extraction = Extraction(cached, 0, 0)
        extracted = extraction.quotation
        quotation = Quotation(
            **extracted.model_dump(),
            document_id=row["id"],
            file_hash=row["file_hash"],
            supplier_id=row["supplier_id"],
            validation_warnings=validation_warnings(extracted, row["supplier_name"]),
        )
        usage = LLMUsage(
            model=self._extractor.name,
            provider=self._extractor.provider,
            input_tokens=extraction.input_tokens,
            output_tokens=extraction.output_tokens,
            source="mcp:documents",
            cache_hit=cached is not None,
        )
        return quotation, usage

    def _read_verified(self, row: RowMapping) -> bytes:
        path = self._store / storage_path(row["request_id"], row["file_hash"])
        try:
            content = path.read_bytes()
        except OSError as error:
            raise ToolExecutionError(
                "extraction_failed", "the stored file cannot be read"
            ) from error
        if hashlib.sha256(content).hexdigest() != row["file_hash"]:
            raise ToolExecutionError(
                "extraction_failed", "the stored file does not match its recorded hash"
            )
        return content

    async def _cached(self, file_hash: str) -> ExtractedQuotation | None:
        key = {"file_hash": file_hash, "extractor": self._extractor.name}
        async with self._engine.connect() as connection:
            stored = await connection.scalar(_CACHED, key)
        if stored is None:
            return None
        try:
            return ExtractedQuotation.model_validate_json(stored)
        except ValidationError:
            # Written under an older schema: extract again and overwrite it.
            return None

    async def _remember(self, file_hash: str, extraction: Extraction) -> None:
        async with self._engine.begin() as connection:
            await connection.execute(
                _STORE,
                {
                    "file_hash": file_hash,
                    "extractor": self._extractor.name,
                    "extracted": extraction.quotation.model_dump_json(),
                    "input_tokens": extraction.input_tokens,
                    "output_tokens": extraction.output_tokens,
                },
            )


def build_server(settings: Settings, extractor: Extractor | None = None) -> FastMCP:
    docs_engine = create_engine("docs", settings)
    audit_engine = create_engine("audit", settings)
    audit = ToolAudit(AuditService(audit_engine), "documents")
    reader = QuotationReader(
        docs_engine, settings.quotation_store_dir, extractor or get_extractor(settings)
    )

    @asynccontextmanager
    async def lifespan(_: FastMCP) -> AsyncIterator[None]:
        yield
        await docs_engine.dispose()
        await audit_engine.dispose()

    server = FastMCP("documents", lifespan=lifespan)
    add_health_route(server)

    @server.tool
    async def list_documents(request_id: UUID) -> dict[str, Any]:
        """List the quotation files attached to a purchase request."""
        async with audit.call("list_documents", request_id=str(request_id)) as outcome:
            documents = await reader.list_documents(request_id)
            outcome["count"] = len(documents)
            return {"documents": documents}

    @server.tool
    async def extract_quotation(document_id: UUID) -> dict[str, Any]:
        """Read one uploaded quotation; returns its validated content, model usage and cache use."""
        async with audit.call("extract_quotation", document_id=str(document_id)) as outcome:
            quotation, usage = await reader.extract(document_id)
            outcome["file_hash"] = quotation.file_hash
            outcome["extractor"] = usage.model
            outcome["cache_hit"] = usage.cache_hit
            outcome["warnings"] = len(quotation.validation_warnings)
            return {
                "quotation": quotation.model_dump(mode="json"),
                "usage": usage.model_dump(mode="json"),
                "cache_hit": usage.cache_hit,
            }

    return server


def main() -> None:
    settings = get_settings()
    serve(build_server(settings), settings.require("mcp_docs_token"), settings.mcp_port)


if __name__ == "__main__":
    main()
