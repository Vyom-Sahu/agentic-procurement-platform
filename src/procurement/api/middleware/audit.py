"""Audit of changes: one "api" chain row per state-changing request, login attempt and admin audit
read. Other reads, including console polling, are not audited. Never records passwords or files.
"""

import hashlib
import json
import logging
import time
from typing import Any

from starlette.datastructures import Headers
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from procurement.audit.service import AuditEvent, AuditService
from procurement.auth.protocol import Principal

logger = logging.getLogger(__name__)

CHANGING_METHODS = {"POST", "PUT", "PATCH", "DELETE"}
AUDITED_READS = {"/admin/audit", "/admin/audit/verify"}
MAX_BODY_BYTES = 16 * 1024
MAX_BODY_DEPTH = 32
JSON_SUFFIXES = ("/json", "+json")


class JsonBodyCapture:
    """Buffers the start of a JSON body and replays it, so the handler still gets all of it."""

    def __init__(self, receive: Receive) -> None:
        self._receive = receive
        self._replay: list[Message] = []
        self._body = b""
        self._digest = hashlib.sha256()
        self._size = 0

    async def prefetch(self) -> None:
        while self._size <= MAX_BODY_BYTES:
            message = await self._receive()
            self._replay.append(message)
            self._record(message)
            if message["type"] != "http.request" or not message.get("more_body", False):
                break

    def _record(self, message: Message) -> None:
        chunk = message.get("body", b"")
        self._size += len(chunk)
        self._digest.update(chunk)
        if self._size <= MAX_BODY_BYTES:
            self._body += chunk

    async def receive(self) -> Message:
        if self._replay:
            return self._replay.pop(0)
        message = await self._receive()
        self._record(message)
        return message

    def summary(self) -> Any:
        if self._size > MAX_BODY_BYTES:
            return {"truncated": True, "sha256": self._digest.hexdigest()}
        try:
            body = json.loads(self._body) if self._body else None
        except ValueError:
            return {"invalid_json": True, "sha256": self._digest.hexdigest()}
        except RecursionError:
            return {"too_deep": True, "sha256": self._digest.hexdigest()}
        if _deeper_than(body, MAX_BODY_DEPTH):
            return {"too_deep": True, "sha256": self._digest.hexdigest()}
        return body


def _deeper_than(value: Any, limit: int) -> bool:
    level = [value]
    for _ in range(limit):
        level = [
            child
            for item in level
            if isinstance(item, dict | list)
            for child in (item.values() if isinstance(item, dict) else item)
        ]
    return any(isinstance(item, dict | list) for item in level)


class AuditMiddleware:
    """Pure ASGI. The audit service is looked up per request, once the application is running."""

    def __init__(self, app: ASGIApp) -> None:
        self._app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http" or not self._is_audited(scope):
            await self._app(scope, receive, send)
            return
        state: dict[str, Any] = scope.setdefault("state", {})
        headers = Headers(scope=scope)
        content_type = headers.get("content-type", "").partition(";")[0].strip().lower()
        is_auth = scope["path"].startswith("/auth/")
        capture: JsonBodyCapture | None = None
        is_json = content_type.startswith("application/") and content_type.endswith(JSON_SUFFIXES)
        if is_json and not is_auth:
            capture = JsonBodyCapture(receive)
            await capture.prefetch()

        status = 500

        async def recording_send(message: Message) -> None:
            nonlocal status
            if message["type"] == "http.response.start":
                status = message["status"]
            await send(message)

        started = time.perf_counter()
        try:
            await self._app(scope, capture.receive if capture else receive, recording_send)
        finally:
            details: dict[str, Any] = {
                "method": scope["method"],
                "path": scope["path"],
                "status": status,
                "duration_ms": round((time.perf_counter() - started) * 1000, 1),
                "client": scope["client"][0] if scope.get("client") else None,
            }
            if capture:
                details["body"] = capture.summary()
            elif content_type == "multipart/form-data":
                length = headers.get("content-length")
                details["body"] = {
                    "content_type": "multipart/form-data",
                    "content_length": int(length) if length and length.isdigit() else None,
                }
            if "login_username" in state:
                details["username"] = state["login_username"]
            await self._write(scope["app"].state.container.audit, state.get("principal"), details)

    @staticmethod
    def _is_audited(scope: Scope) -> bool:
        return scope["method"] in CHANGING_METHODS or (
            scope["method"] == "GET" and scope["path"].rstrip("/") in AUDITED_READS
        )

    @staticmethod
    async def _write(
        audit: AuditService, principal: Principal | None, details: dict[str, Any]
    ) -> None:
        event = AuditEvent(
            actor_type="user",
            actor_id=str(principal.user_id) if principal else "anon",
            event_type="http_request",
            resource=details["path"],
            details={**details, "principal": principal.email if principal else "anon"},
        )
        try:
            await audit.append("api", event)
        except Exception:
            # The response is already on its way; losing the record must at least be loud.
            logger.exception("audit write failed for %s %s", details["method"], details["path"])
