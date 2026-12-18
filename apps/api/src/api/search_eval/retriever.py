"""The retriever contract and the name -> factory registry (spec 005)."""

from collections.abc import Callable
from typing import Protocol

from sqlalchemy import Engine

from api.retrieval.bm25 import bm25_factory
from api.retrieval.hybrid import hybrid_factory
from api.retrieval.vector import vector_factory


class Retriever(Protocol):
    """Ranks products for a query. An optional ``config`` dict is copied into the summary."""

    name: str

    def search(
        self, query: str, k: int
    ) -> list[int]: ...  # <= k distinct ids, best first


type Factory = Callable[[Engine], Retriever]  # loads what it needs through the engine

RETRIEVERS: dict[
    str, Factory
] = {  # names the CLI can run; each retriever spec adds one
    "bm25": bm25_factory,
    "vector": vector_factory,
    "hybrid": hybrid_factory,
}
