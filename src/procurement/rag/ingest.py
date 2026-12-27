"""Ingest the policy and history documents. Unchanged files are skipped, changed ones replaced."""

import argparse
import asyncio
import hashlib
import json
from pathlib import Path

from langchain_core.embeddings import Embeddings
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine

from procurement.db.base import create_engine
from procurement.embeddings import get_embeddings
from procurement.rag.chunking import chunk_markdown, count_tokens, document_title
from procurement.rag.retriever import DocType, vector_literal

FOLDERS: dict[str, DocType] = {"policies": "policy", "history": "history"}

_UNCHANGED = text("SELECT 1 FROM rag.documents WHERE source_path = :source_path AND sha256 = :sha")
_UPSERT_DOCUMENT = text("""
    INSERT INTO rag.documents (source_path, title, doc_type, sha256)
    VALUES (:source_path, :title, :doc_type, :sha)
    ON CONFLICT (source_path) DO UPDATE
        SET title = excluded.title, doc_type = excluded.doc_type, sha256 = excluded.sha256
    RETURNING id
""")
_DELETE_CHUNKS = text("DELETE FROM rag.chunks WHERE document_id = :document_id")
_INSERT_CHUNK = text("""
    INSERT INTO rag.chunks (document_id, ord, section, text, embedding, metadata)
    VALUES (:document_id, :ord, :section, :text,
            CAST(CAST(:embedding AS text) AS vector), CAST(CAST(:metadata AS text) AS jsonb))
""")


async def ingest_file(
    engine: AsyncEngine, embeddings: Embeddings, path: Path, doc_type: DocType
) -> int:
    """Store one document; return the number of chunks written, 0 when it is unchanged."""
    content = await asyncio.to_thread(path.read_bytes)
    markdown = content.decode("utf-8")
    sha = hashlib.sha256(content).hexdigest()
    source_path = f"{path.parent.name}/{path.name}"
    async with engine.connect() as connection:
        if await connection.scalar(_UNCHANGED, {"source_path": source_path, "sha": sha}):
            return 0
    chunks = chunk_markdown(markdown)
    # The heading path carries much of the meaning, so it is embedded together with the text.
    vectors = await asyncio.to_thread(
        embeddings.embed_documents, [f"{chunk.section}\n{chunk.text}" for chunk in chunks]
    )
    async with engine.begin() as connection:
        document_id = await connection.scalar(
            _UPSERT_DOCUMENT,
            {
                "source_path": source_path,
                "title": document_title(markdown),
                "doc_type": doc_type,
                "sha": sha,
            },
        )
        await connection.execute(_DELETE_CHUNKS, {"document_id": document_id})
        await connection.execute(
            _INSERT_CHUNK,
            [
                {
                    "document_id": document_id,
                    "ord": ord_,
                    "section": chunk.section,
                    "text": chunk.text,
                    "embedding": vector_literal(vector),
                    "metadata": json.dumps({"tokens": count_tokens(chunk.text)}),
                }
                for ord_, (chunk, vector) in enumerate(zip(chunks, vectors, strict=True), start=1)
            ],
        )
    return len(chunks)


async def ingest_corpus(engine: AsyncEngine, embeddings: Embeddings, root: Path) -> dict[str, int]:
    """Ingest every document below root; return the chunks written per file."""
    files = [
        (path, doc_type)
        for folder, doc_type in FOLDERS.items()
        for path in sorted((root / folder).glob("*.md"))
    ]
    if not files:
        raise FileNotFoundError(f"no documents found below {root}")
    return {path.name: await ingest_file(engine, embeddings, path, kind) for path, kind in files}


async def _main(root: Path) -> None:
    engine = create_engine("app")
    try:
        written = await ingest_corpus(engine, get_embeddings(), root)
        async with engine.connect() as connection:
            total = await connection.scalar(text("SELECT count(*) FROM rag.chunks"))
    finally:
        await engine.dispose()
    changed = sum(1 for count in written.values() if count)
    print(f"ingested {len(written)} documents ({changed} changed), {total} chunks in total")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, default=Path("data"))
    asyncio.run(_main(parser.parse_args().root))
