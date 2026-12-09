"""embed_texts (spec 006): embed cache misses in chunks, committing each chunk before the
next so a crashed run resumes. Vectors are checked and scaled to unit length."""

import hashlib
from collections.abc import Sequence
from typing import Protocol

import numpy as np

from api.embeddings.cache import VectorCache

DIMS = 1536
CHUNK_SIZE = 100


class Embedder(Protocol):
    model: str
    dims: int

    def embed(self, texts: list[str]) -> Sequence[Sequence[float]]: ...  # one per text


class EmbeddingError(RuntimeError):
    """An embedder returned something unusable, or a cache-only run missed."""


def embed_texts(
    embedder: Embedder,
    cache: VectorCache,
    items: Sequence[tuple[str, str]],  # (key, text)
    chunk_size: int = CHUNK_SIZE,
) -> list[np.ndarray]:
    """Unit float32 vectors for the items, in order. Only cache misses are embedded."""
    model, dims = embedder.model, embedder.dims
    keys = [key for key, _ in items]
    shas = [hashlib.sha256(text.encode()).hexdigest() for _, text in items]
    out = [cache.get(model, dims, k, s) for k, s in zip(keys, shas)]
    missing = [i for i, v in enumerate(out) if v is None]
    for start in range(0, len(missing), chunk_size):
        chunk = missing[start : start + chunk_size]
        raw = embedder.embed([items[i][1] for i in chunk])
        if len(raw) != len(chunk):
            raise EmbeddingError(
                f"got {len(raw)} vectors for {len(chunk)} texts from key {keys[chunk[0]]!r}"
            )
        vectors = [_unit(v, dims, keys[i]) for v, i in zip(raw, chunk)]
        rows = [(keys[i], shas[i], v) for i, v in zip(chunk, vectors)]
        cache.put_many(model, dims, rows)
        for i, v in zip(chunk, vectors):
            out[i] = v
    return out  # type: ignore[return-value]  # every None was filled above


def _unit(raw: Sequence[float], dims: int, key: str) -> np.ndarray:
    v = np.asarray(raw, dtype=np.float64)
    if v.shape != (dims,):
        raise EmbeddingError(f"vector for {key!r} has shape {v.shape}, not ({dims},)")
    if not np.isfinite(v).all():
        raise EmbeddingError(f"vector for {key!r} contains NaN or infinity")
    if (norm := np.linalg.norm(v)) == 0:
        raise EmbeddingError(f"vector for {key!r} is all zeros")
    return (v / norm).astype(np.float32)


class CacheOnlyEmbedder:
    """For offline runs (the full WANDS test): any text reaching embed() was a cache miss."""

    def __init__(self, model: str, dims: int = DIMS) -> None:
        self.model, self.dims = model, dims

    def embed(self, texts: list[str]) -> Sequence[Sequence[float]]:
        raise EmbeddingError(
            f"{len(texts)} texts are not in the embedding cache. Fill it with network access:"
            " uv run --env-file .env --package api python -m api.embeddings.embed_products"
        )
