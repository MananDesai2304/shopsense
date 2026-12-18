"""Hybrid retriever (spec 006e): Reciprocal Rank Fusion of the BM25 and vector rankings.

Each leg is asked for its top 100. A product scores the sum of 1 / (60 + rank) over the legs
that returned it, ranks from 1. Equal scores rank by product_id ascending. Scores are exact
fractions: as floats, equal sums of different ranks can differ in the last bit.
"""

from collections import defaultdict
from collections.abc import Iterable, Sequence
from fractions import Fraction
from pathlib import Path
from typing import Any

from sqlalchemy import Engine

from api.embeddings.embed import Embedder
from api.retrieval.bm25 import BM25Retriever, bm25_factory
from api.retrieval.vector import VectorRetriever, vector_factory

RRF_K = 60
DEPTH = 100  # ids asked of each leg


def rrf(rankings: Iterable[Sequence[int]]) -> list[int]:
    """Every id in any ranking, best fused score first."""
    scores: defaultdict[int, Fraction] = defaultdict(Fraction)
    for ranking in rankings:
        for rank, pid in enumerate(ranking, start=1):
            scores[pid] += Fraction(1, RRF_K + rank)
    return sorted(scores, key=lambda pid: (-scores[pid], pid))


class HybridRetriever:
    name = "hybrid"

    def __init__(self, bm25: BM25Retriever, vector: VectorRetriever) -> None:
        self._bm25, self._vector = bm25, vector
        self.config: dict[str, Any] = {
            "rrf_k": RRF_K,
            "depth": DEPTH,
            "bm25": bm25.config,
            "vector": vector.config,
        }

    def search(self, query: str, k: int) -> list[int]:
        """At most k distinct product_ids, best first."""
        if k <= 0:
            return []
        legs = (self._bm25, self._vector)
        return rrf(leg.search(query, DEPTH) for leg in legs)[:k]

    def close(self) -> None:
        self._vector.close()


def hybrid_factory(
    engine: Engine, *, embedder: Embedder | None = None, cache_path: Path | None = None
) -> HybridRetriever:
    """Both legs. The vector leg first, so a missing embedding fails before BM25 is built."""
    vector = vector_factory(engine, embedder=embedder, cache_path=cache_path)
    return HybridRetriever(bm25_factory(engine), vector)
