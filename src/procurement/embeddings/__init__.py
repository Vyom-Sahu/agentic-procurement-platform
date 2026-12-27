"""Embeddings adapters behind the LangChain Embeddings interface."""

import threading
from functools import lru_cache
from pathlib import Path

from fastembed import TextEmbedding
from langchain_core.embeddings import Embeddings

from procurement.config import ConfigError, Settings, get_settings

FASTEMBED_MODEL = "BAAI/bge-small-en-v1.5"


class NotConfigured(ConfigError):
    """The selected embeddings provider has no credentials."""


class LocalFastEmbed(Embeddings):
    """Local ONNX embeddings, loaded from the prewarmed cache without network access."""

    def __init__(self, cache_dir: Path) -> None:
        self._cache_dir = cache_dir
        self._model: TextEmbedding | None = None
        self._lock = threading.Lock()

    def _load(self) -> TextEmbedding:
        with self._lock:
            if self._model is None:
                try:
                    self._model = TextEmbedding(
                        FASTEMBED_MODEL, cache_dir=str(self._cache_dir), local_files_only=True
                    )
                except Exception as error:
                    raise ConfigError(
                        f"embedding model not found in {self._cache_dir}: "
                        "run `make prewarm-models` once"
                    ) from error
            return self._model

    def embed_documents(self, texts: list[str]) -> list[list[float]]:
        return [[float(x) for x in vector] for vector in self._load().embed(texts)]

    def embed_query(self, text: str) -> list[float]:
        return [float(x) for x in next(iter(self._load().query_embed(text)))]


class VoyageEmbeddings(Embeddings):
    """Seam for a hosted provider; this prototype ships only the local one."""

    def __init__(self, settings: Settings) -> None:
        if settings.voyage_api_key is None:
            raise NotConfigured("VOYAGE_API_KEY is not set; use EMBEDDINGS_PROVIDER=fastembed")
        raise NotConfigured("the hosted embeddings adapter is not part of this prototype")

    def embed_documents(self, texts: list[str]) -> list[list[float]]:
        raise NotConfigured("the hosted embeddings adapter is not part of this prototype")

    def embed_query(self, text: str) -> list[float]:
        raise NotConfigured("the hosted embeddings adapter is not part of this prototype")


@lru_cache(maxsize=1)
def get_embeddings() -> Embeddings:
    settings = get_settings()
    if settings.embeddings_provider == "voyage":
        return VoyageEmbeddings(settings)
    return LocalFastEmbed(settings.fastembed_cache)
