"""Download the embedding model once, so everything afterwards runs offline."""

from fastembed import TextEmbedding

from procurement.config import get_settings
from procurement.embeddings import FASTEMBED_MODEL, LocalFastEmbed


def main() -> None:
    settings = get_settings()
    cache = settings.fastembed_cache
    cache.mkdir(parents=True, exist_ok=True)
    TextEmbedding(FASTEMBED_MODEL, cache_dir=str(cache))
    dimension = len(LocalFastEmbed(cache).embed_query("ready"))
    if dimension != settings.embedding_dim:
        raise SystemExit(f"EMBEDDING_DIM={settings.embedding_dim}, but the model has {dimension}")
    print(f"embedding model ready in {cache} ({dimension} dimensions)")


if __name__ == "__main__":
    main()
