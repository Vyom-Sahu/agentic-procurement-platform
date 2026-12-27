"""Standalone mock of a supplier portal with deterministic failure injection.

Failures are requested per call with the header X-Inject-Fail, or per endpoint with the environment
variable PORTAL_FAIL_ENDPOINTS, for example "/delivery-estimates:503,/rfq:timeout". Modes are 503,
timeout and malformed. /health is never affected.
"""

import asyncio
import json
import os
from pathlib import Path
from typing import Any, Literal, get_args

from fastapi import FastAPI, HTTPException, Request, Response
from pydantic import BaseModel, Field
from starlette.middleware.base import RequestResponseEndpoint

DATA_FILE = Path(__file__).with_name("data.json")
FailureMode = Literal["503", "timeout", "malformed"]
# Longer than the 10 s timeout of the supplier-api server.
TIMEOUT_DELAY_S = 15.0


class RfqRequest(BaseModel):
    supplier_id: int
    sku: str
    quantity: int = Field(gt=0)


def parse_fail_endpoints(raw: str) -> dict[str, FailureMode]:
    """Parse "/path:mode,/path:mode"; an unknown mode is a configuration error."""
    failures: dict[str, FailureMode] = {}
    for entry in filter(None, (part.strip() for part in raw.split(","))):
        path, _, mode = entry.rpartition(":")
        if not path.startswith("/") or mode not in get_args(FailureMode):
            raise ValueError(f"invalid PORTAL_FAIL_ENDPOINTS entry: {entry!r}")
        failures[path] = mode  # type: ignore[assignment]
    return failures


def create_app(
    fail_endpoints: str | None = None, timeout_delay_s: float = TIMEOUT_DELAY_S
) -> FastAPI:
    if fail_endpoints is None:
        fail_endpoints = os.environ.get("PORTAL_FAIL_ENDPOINTS", "")
    failures = parse_fail_endpoints(fail_endpoints)
    data: dict[str, Any] = json.loads(DATA_FILE.read_text(encoding="utf-8"))
    quotes: dict[str, str] = dict(data["quotes"])
    app = FastAPI(title="Mock supplier portal")

    @app.middleware("http")
    async def inject_failure(request: Request, call_next: RequestResponseEndpoint) -> Response:
        path = request.url.path
        if path == "/health":
            return await call_next(request)
        mode = request.headers.get("x-inject-fail") or next(
            (mode for prefix, mode in failures.items() if path.startswith(prefix)), None
        )
        if mode == "503":
            return Response('{"detail": "injected failure"}', 503, media_type="application/json")
        if mode == "timeout":
            await asyncio.sleep(timeout_delay_s)
            return Response('{"detail": "injected timeout"}', 504, media_type="application/json")
        if mode == "malformed":
            return Response('{"days": ', 200, media_type="application/json")
        return await call_next(request)

    @app.get("/health")
    async def health() -> dict[str, bool]:
        return {"ok": True}

    @app.get("/suppliers/{supplier_id}/catalog")
    async def catalog(supplier_id: int) -> list[dict[str, Any]]:
        items: list[dict[str, Any]] | None = data["catalog"].get(str(supplier_id))
        if items is None:
            raise HTTPException(404, "unknown supplier")
        return items

    @app.get("/delivery-estimates")
    async def delivery_estimate(supplier_id: int, sku: str) -> dict[str, Any]:
        estimate = data["delivery_estimates"].get(str(supplier_id), {}).get(sku)
        if estimate is None:
            raise HTTPException(404, "no estimate for this supplier and sku")
        return {"supplier_id": supplier_id, "sku": sku, **estimate}

    @app.get("/quotes/{ref}/status")
    async def quote_status(ref: str) -> dict[str, str]:
        if ref not in quotes:
            raise HTTPException(404, "unknown quote reference")
        return {"ref": ref, "status": quotes[ref]}

    @app.post("/rfq", status_code=201)
    async def request_quote(rfq: RfqRequest) -> dict[str, str]:
        if str(rfq.supplier_id) not in data["catalog"]:
            raise HTTPException(404, "unknown supplier")
        ref = f"RFQ-{len(quotes) + 1:04d}"
        quotes[ref] = "received"
        return {"ref": ref}

    return app


app = create_app()
