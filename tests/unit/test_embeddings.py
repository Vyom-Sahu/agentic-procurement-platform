from pathlib import Path

import pytest

from procurement.config import ConfigError, get_settings
from procurement.embeddings import LocalFastEmbed, NotConfigured, get_embeddings


def test_local_embeddings_match_the_configured_dimension() -> None:
    settings = get_settings()
    embeddings = LocalFastEmbed(settings.fastembed_cache)
    query = embeddings.embed_query("laptops")
    documents = embeddings.embed_documents(["laptops", "chairs"])
    assert len(query) == settings.embedding_dim == 384
    assert [len(vector) for vector in documents] == [384, 384]
    assert documents == embeddings.embed_documents(["laptops", "chairs"])


def test_missing_model_names_the_make_target(tmp_path: Path) -> None:
    with pytest.raises(ConfigError, match="make prewarm-models"):
        LocalFastEmbed(tmp_path).embed_query("x")


def test_voyage_without_a_key_is_not_configured(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("EMBEDDINGS_PROVIDER", "voyage")
    monkeypatch.delenv("VOYAGE_API_KEY", raising=False)
    get_settings.cache_clear()
    get_embeddings.cache_clear()
    with pytest.raises(NotConfigured, match="VOYAGE_API_KEY"):
        get_embeddings()
    get_embeddings.cache_clear()
