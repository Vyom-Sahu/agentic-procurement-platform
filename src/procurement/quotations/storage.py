"""Content-addressed quotation storage.

Paths are built only from the request's UUID and the file's own hash, never from client text.
"""

import asyncio
import hashlib
import os
import re
import unicodedata
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import BinaryIO, Protocol
from uuid import UUID, uuid4

from pypdf import PdfReader

PDF_SIGNATURE = b"%PDF-"
CHUNK_BYTES = 1024 * 1024
_HASH = re.compile(r"[0-9a-f]{64}")


class FileTooLarge(Exception):
    """The file exceeds the configured size."""


class NotAPdf(Exception):
    """The content does not start with the PDF signature."""


class UnreadablePdf(Exception):
    """The PDF cannot be parsed or has no pages."""


class AsyncReadable(Protocol):
    async def read(self, size: int = -1, /) -> bytes: ...


@dataclass(frozen=True)
class ReceivedFile:
    path: Path
    sha256: str
    size_bytes: int


def storage_path(request_id: UUID, file_hash: str) -> str:
    """Return the path relative to the store, <request_id>/<sha256>.pdf."""
    if not _HASH.fullmatch(file_hash):
        raise ValueError("file_hash must be a lowercase sha256 hex digest")
    return f"{UUID(str(request_id))}/{file_hash}.pdf"


def display_filename(raw: str | None) -> str:
    """Reduce the client's file name to harmless display text."""
    name = (raw or "").replace("\\", "/").rsplit("/", 1)[-1]
    name = "".join(char for char in name if unicodedata.category(char)[0] != "C").strip()
    return name[:255] or "quotation.pdf"


def count_pages(path: Path) -> int:
    try:
        pages = len(PdfReader(path, strict=False).pages)
    except Exception as error:
        # pypdf raises many unrelated exception types on malformed input.
        raise UnreadablePdf("the PDF cannot be read") from error
    if pages == 0:
        raise UnreadablePdf("the PDF has no pages")
    return pages


class QuotationStore:
    def __init__(self, root: Path) -> None:
        self._root = root

    @asynccontextmanager
    async def receive(self, source: AsyncReadable, max_bytes: int) -> AsyncIterator[ReceivedFile]:
        """Copy an upload into a temporary file, which is gone when the block ends."""
        folder = self._root / ".tmp"
        folder.mkdir(parents=True, exist_ok=True, mode=0o750)
        path = folder / uuid4().hex
        try:
            with path.open("xb") as target:
                sha256, size = await self._copy(source, target, max_bytes)
            yield ReceivedFile(path, sha256, size)
        finally:
            path.unlink(missing_ok=True)

    @staticmethod
    async def _copy(source: AsyncReadable, target: BinaryIO, max_bytes: int) -> tuple[str, int]:
        digest, size, head = hashlib.sha256(), 0, b""
        while chunk := await source.read(CHUNK_BYTES):
            size += len(chunk)
            if size > max_bytes:
                raise FileTooLarge(f"the file exceeds {max_bytes} bytes")
            if len(head) < len(PDF_SIGNATURE):
                head += chunk[: len(PDF_SIGNATURE)]
            digest.update(chunk)
            await asyncio.to_thread(target.write, chunk)
        if not head.startswith(PDF_SIGNATURE):
            raise NotAPdf("the file is not a PDF")
        return digest.hexdigest(), size

    def keep(self, received: ReceivedFile, request_id: UUID) -> str:
        """Move a received file to its final place and return the relative path."""
        relative = storage_path(request_id, received.sha256)
        target = self._root / relative
        target.parent.mkdir(exist_ok=True, mode=0o750)
        os.replace(received.path, target)
        return relative

    def delete(self, request_id: UUID, file_hash: str) -> None:
        target = self._root / storage_path(request_id, file_hash)
        target.unlink(missing_ok=True)
        if target.parent.is_dir() and not any(target.parent.iterdir()):
            target.parent.rmdir()
