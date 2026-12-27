"""Reject oversized quotation uploads before anything is parsed or written to disk.

Starlette spools the whole multipart body before the handler runs, so a check in the handler would
be too late. The declared length is checked first; the received bytes are counted as well, because
the header can be missing or wrong.
"""

import re

from starlette.responses import JSONResponse
from starlette.types import ASGIApp, Message, Receive, Scope, Send

UPLOAD_PATH = re.compile(r"/requests/[^/]+/quotations/?")


class BodyTooLarge(Exception):
    """Raised inside the application to stop reading the body."""


class UploadBodyLimitMiddleware:
    def __init__(self, app: ASGIApp, max_bytes: int) -> None:
        self._app = app
        self._max_bytes = max_bytes

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if (
            scope["type"] != "http"
            or scope["method"] != "POST"
            or not UPLOAD_PATH.fullmatch(scope["path"])
        ):
            await self._app(scope, receive, send)
            return
        rejection = JSONResponse({"detail": "the upload is too large"}, status_code=413)
        if self._declared_length(scope) > self._max_bytes:
            await rejection(scope, receive, send)
            return

        received = 0
        exceeded = started = False

        async def counting_receive() -> Message:
            nonlocal received, exceeded
            message = await receive()
            received += len(message.get("body", b""))
            if received > self._max_bytes:
                exceeded = True
                raise BodyTooLarge
            return message

        async def guarded_send(message: Message) -> None:
            nonlocal started
            # The framework turns the interrupted read into its own error response: drop it.
            if exceeded and not started:
                return
            started = True
            await send(message)

        try:
            await self._app(scope, counting_receive, guarded_send)
        except BodyTooLarge:
            if started:
                raise
        if exceeded and not started:
            await rejection(scope, receive, send)

    @staticmethod
    def _declared_length(scope: Scope) -> int:
        for name, value in scope["headers"]:
            if name == b"content-length" and value.isdigit():
                return int(value)
        return 0
