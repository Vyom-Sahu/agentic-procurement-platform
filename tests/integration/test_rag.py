import json
from pathlib import Path

import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine, create_async_engine

from procurement.config import get_settings
from procurement.embeddings import get_embeddings
from procurement.rag.chunking import MAX_TOKENS, count_tokens
from procurement.rag.ingest import ingest_corpus, ingest_file
from procurement.rag.retriever import HybridRetriever, RetrievalError

ROOT = Path(__file__).resolve().parents[2]
GOLDEN = json.loads((ROOT / "tests/fixtures/rag_golden.json").read_text())


@pytest.fixture
def retriever(app_engine: AsyncEngine) -> HybridRetriever:
    return HybridRetriever(app_engine, get_embeddings())


async def test_whole_corpus_is_ingested(app_engine: AsyncEngine) -> None:
    query = text(
        "SELECT d.source_path, c.section, c.text, vector_dims(c.embedding) AS dim "
        "FROM rag.documents d LEFT JOIN rag.chunks c ON c.document_id = d.id"
    )
    async with app_engine.connect() as connection:
        rows = (await connection.execute(query)).all()
    files = {f"{path.parent.name}/{path.name}" for path in (ROOT / "data").glob("*/*.md")}
    assert len(files) == 16
    assert {row.source_path for row in rows} == files
    assert all(row.section and 0 < count_tokens(row.text) <= MAX_TOKENS for row in rows)
    assert {row.dim for row in rows} == {get_settings().embedding_dim}


async def test_ingesting_again_changes_nothing(app_engine: AsyncEngine) -> None:
    query = text("SELECT id FROM rag.chunks ORDER BY id")
    async with app_engine.connect() as connection:
        before = (await connection.scalars(query)).all()
    written = await ingest_corpus(app_engine, get_embeddings(), ROOT / "data")
    assert set(written.values()) == {0}
    async with app_engine.connect() as connection:
        assert (await connection.scalars(query)).all() == before


async def test_a_changed_file_replaces_its_chunks(app_engine: AsyncEngine, tmp_path: Path) -> None:
    path = tmp_path / "policies" / "temporary.md"
    path.parent.mkdir()
    query = text(
        "SELECT c.text FROM rag.chunks c JOIN rag.documents d ON d.id = c.document_id "
        "WHERE d.source_path = 'policies/temporary.md' ORDER BY c.ord"
    )
    try:
        for body, expected in (
            ("## One\n\nFirst.\n\n## Two\n\nSecond.", ["First.", "Second."]),
            ("## One\n\nChanged.", ["Changed."]),
        ):
            path.write_text(f"# Temporary\n\n{body}\n")
            assert await ingest_file(app_engine, get_embeddings(), path, "policy") == len(expected)
            async with app_engine.connect() as connection:
                assert (await connection.scalars(query)).all() == expected
    finally:
        async with app_engine.begin() as connection:
            await connection.execute(
                text("DELETE FROM rag.documents WHERE source_path = 'policies/temporary.md'")
            )


async def test_recall_at_5(retriever: HybridRetriever) -> None:
    missed = []
    for case in GOLDEN:
        hits = await retriever.hybrid_search(case["query"], k=5)
        assert len(hits) == 5
        if case["document"] not in {hit.citation_id.split(":")[1].split("#")[0] for hit in hits}:
            missed.append(case["query"])
    assert len(GOLDEN) == 12
    assert 1 - len(missed) / len(GOLDEN) >= 0.8, missed


async def test_results_are_ranked_cited_and_filtered(retriever: HybridRetriever) -> None:
    hits = await retriever.hybrid_search("orders above the approved budget")
    assert len(hits) == 6
    assert [hit.score for hit in hits] == sorted((hit.score for hit in hits), reverse=True)
    assert hits[0].citation_id == "policy:approval-thresholds#2"
    assert hits[0].section == "Approval thresholds > Orders above their budget"
    assert hits[0].doc_title == "Approval thresholds"
    history = await retriever.hybrid_search("orders above the approved budget", doc_type="history")
    assert history
    assert all(hit.citation_id.startswith("history:") for hit in history)


async def test_no_matching_documents_gives_an_empty_list(
    app_engine: AsyncEngine, retriever: HybridRetriever
) -> None:
    async with app_engine.begin() as connection:
        await connection.execute(text("DELETE FROM rag.documents WHERE doc_type = 'history'"))
    try:
        assert await retriever.hybrid_search("on-time delivery", doc_type="history") == []
    finally:
        await ingest_corpus(app_engine, get_embeddings(), ROOT / "data")


async def test_unreachable_database_is_a_typed_error() -> None:
    engine = create_async_engine("postgresql+asyncpg://nobody@127.0.0.1:1/none")
    with pytest.raises(RetrievalError):
        await HybridRetriever(engine, get_embeddings()).hybrid_search("anything")
    await engine.dispose()
