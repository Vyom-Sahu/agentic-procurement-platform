"""Hybrid retrieval: vector and full-text search fused by reciprocal rank in one query."""

import asyncio
from collections.abc import Sequence
from functools import lru_cache
from typing import Literal

from langchain_core.embeddings import Embeddings
from pydantic import BaseModel
from sqlalchemy import text
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.ext.asyncio import AsyncEngine, create_async_engine
from sqlalchemy.pool import NullPool

from procurement.config import get_settings
from procurement.db.base import asyncpg_url
from procurement.embeddings import get_embeddings

DocType = Literal["policy", "history"]

# Each arm contributes its 50 best chunks; a chunk scores 1 / (60 + rank) per arm. The vector arm
# has no distance cut-off: the fused ranking decides.
_SEARCH = text("""
    WITH vector_hits AS (
        SELECT id, row_number() OVER (ORDER BY distance, id) AS rank
        FROM (
            SELECT c.id, c.embedding <=> CAST(CAST(:embedding AS text) AS vector) AS distance
            FROM rag.chunks c JOIN rag.documents d ON d.id = c.document_id
            WHERE CAST(:doc_type AS text) IS NULL OR d.doc_type = :doc_type
            ORDER BY distance
            LIMIT 50
        ) nearest
    ),
    text_hits AS (
        SELECT id, row_number() OVER (ORDER BY relevance DESC, id) AS rank
        FROM (
            SELECT c.id, ts_rank(c.tsv, q) AS relevance
            FROM rag.chunks c JOIN rag.documents d ON d.id = c.document_id,
                 websearch_to_tsquery('english', :query) AS q
            WHERE c.tsv @@ q AND (CAST(:doc_type AS text) IS NULL OR d.doc_type = :doc_type)
            ORDER BY relevance DESC, c.id
            LIMIT 50
        ) matching
    ),
    fused AS (
        SELECT id, coalesce(1.0 / (60 + v.rank), 0) + coalesce(1.0 / (60 + t.rank), 0) AS score
        FROM vector_hits v FULL OUTER JOIN text_hits t USING (id)
    )
    SELECT c.text, c.section, d.title AS doc_title, CAST(f.score AS double precision) AS score,
           d.doc_type || ':' || regexp_replace(d.source_path, '^.*/|[.]md$', '', 'g')
               || '#' || c.ord AS citation_id
    FROM fused f JOIN rag.chunks c ON c.id = f.id JOIN rag.documents d ON d.id = c.document_id
    ORDER BY f.score DESC, c.id
    LIMIT :k
""")
# The index scan must be allowed to return at least as many candidates as the query asks for.
_INDEX_CANDIDATES = text("SET LOCAL hnsw.ef_search = 100")


class RetrievalError(Exception):
    """The document store could not be queried."""


class RetrievedChunk(BaseModel):
    text: str
    section: str
    doc_title: str
    score: float
    citation_id: str


def vector_literal(vector: Sequence[float]) -> str:
    return f"[{','.join(map(repr, vector))}]"


class HybridRetriever:
    def __init__(self, engine: AsyncEngine, embeddings: Embeddings) -> None:
        self._engine = engine
        self._embeddings = embeddings

    async def hybrid_search(
        self, query: str, k: int = 6, doc_type: DocType | None = None
    ) -> list[RetrievedChunk]:
        embedding = await asyncio.to_thread(self._embeddings.embed_query, query)
        parameters = {
            "embedding": vector_literal(embedding),
            "query": query,
            "doc_type": doc_type,
            "k": k,
        }
        try:
            async with self._engine.begin() as connection:
                await connection.execute(_INDEX_CANDIDATES)
                rows = (await connection.execute(_SEARCH, parameters)).mappings().all()
        except (SQLAlchemyError, OSError) as error:
            raise RetrievalError(f"document search failed: {type(error).__name__}") from error
        return [RetrievedChunk.model_validate(dict(row)) for row in rows]


@lru_cache(maxsize=1)
def get_retriever() -> HybridRetriever:
    """The retriever of the graph nodes. It opens a connection per search and holds none."""
    url = asyncpg_url(get_settings().dsn("app"))
    return HybridRetriever(create_async_engine(url, poolclass=NullPool), get_embeddings())
