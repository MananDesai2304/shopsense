"""Vector retriever (spec 006d): pgvector cosine distance over products.embedding.

The query is embedded as query_text(query) through embed_texts, so a query seen before is a
cache hit. Each search runs in its own transaction with SET LOCAL hnsw.ef_search = 200: HNSW
returns at most ef_search rows (pgvector's default is 40), which would cut hybrid's top-100.
It also sets hnsw.iterative_scan = off, so a server default cannot change the results.
Equal distances rank by product_id ascending, sorted in Python so the SQL keeps the index.
"""

from pathlib import Path
from typing import Any

from pgvector.sqlalchemy import Vector
from sqlalchemy import Engine, bindparam, text

from api.embeddings.cache import VectorCache
from api.embeddings.embed import DIMS, Embedder, embed_texts
from api.embeddings.text import QUERY_KEY, TEXT_FIELDS, document_text, query_text
from api.embeddings.vertex import VertexEmbedder

EF_SEARCH = 200
# pgvector's defaults, which migration 0002 builds the index with.
HNSW_M = 16
HNSW_EF_CONSTRUCTION = 64
EMBED_COMMAND = (
    "uv run --env-file .env --package api python -m api.embeddings.embed_products"
)

COUNT_NULL = text("SELECT count(*) FROM products WHERE embedding IS NULL")
SEARCH = text(
    "SELECT product_id, embedding <=> CAST(:q AS vector) AS d FROM products"
    " ORDER BY embedding <=> CAST(:q AS vector) LIMIT :k"
).bindparams(bindparam("q", type_=Vector(DIMS)))
# pg_settings lists hnsw.* only once the session has loaded pgvector's library.
LOAD_PGVECTOR = text("SELECT '[1]'::vector")
HAS_ITERATIVE_SCAN = text(
    "SELECT EXISTS (SELECT 1 FROM pg_settings WHERE name = 'hnsw.iterative_scan')"
)


class MissingEmbeddingsError(RuntimeError):
    """Some products have no embedding yet; embed_products must run first."""


class VectorRetriever:
    name = "vector"

    def __init__(self, engine: Engine, embedder: Embedder, cache: VectorCache) -> None:
        self._engine, self._embedder, self._cache = engine, embedder, cache
        placeholders = {f: f"{{{f}}}" for f in ("name", *TEXT_FIELDS)}
        self.config: dict[str, Any] = {
            "model": embedder.model,
            "dims": embedder.dims,
            "document_text": document_text(placeholders),
            "query_text": query_text("{query}"),
            "distance": "cosine",
            "index": "hnsw",
            "hnsw": {
                "m": HNSW_M,
                "ef_construction": HNSW_EF_CONSTRUCTION,
                "ef_search": EF_SEARCH,
            },
        }

    def search(self, query: str, k: int) -> list[int]:
        """At most k distinct product_ids, nearest first."""
        if k <= 0:
            return []
        [q] = embed_texts(self._embedder, self._cache, [(QUERY_KEY, query_text(query))])
        with self._engine.begin() as conn:
            conn.execute(LOAD_PGVECTOR)
            conn.execute(text(f"SET LOCAL hnsw.ef_search = {EF_SEARCH}"))
            if conn.execute(HAS_ITERATIVE_SCAN).scalar_one():  # pgvector 0.8+
                conn.execute(text("SET LOCAL hnsw.iterative_scan = off"))
            rows = conn.execute(SEARCH, {"q": q, "k": k}).all()
        return [pid for pid, _ in sorted(rows, key=lambda r: (r.d, r.product_id))]

    def close(self) -> None:
        self._cache.close()


def vector_factory(
    engine: Engine, *, embedder: Embedder | None = None, cache_path: Path | None = None
) -> VectorRetriever:
    """Check every product is embedded, then open the cache and the embedder.

    The check comes first, so a missing embedding fails before any Google client is built.
    Tests and the offline WANDS run pass their own embedder and cache.
    """
    with engine.connect() as conn:
        if missing := conn.execute(COUNT_NULL).scalar_one():
            raise MissingEmbeddingsError(
                f"{missing} products have no embedding. Fill them with: {EMBED_COMMAND}"
            )
    if embedder is None:
        embedder = VertexEmbedder()
    return VectorRetriever(
        engine, embedder, VectorCache(cache_path or _default_cache())
    )


def _default_cache() -> Path:  # the file embed_products fills
    root = next(p for p in Path(__file__).resolve().parents if (p / "uv.lock").exists())
    return root / "data" / "embeddings" / "cache.sqlite"
