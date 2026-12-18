"""Spec 006e, criteria 35-38: the hybrid retriever. The factory test needs Docker.

The fusion tests use stub legs. The factory test uses FakeEmbedder: no test reaches Google.
"""

from contextlib import closing
from pathlib import Path

import pytest
from fakes import FakeEmbedder
from sqlalchemy import Engine, text

from api.embeddings.cache import VectorCache
from api.embeddings.embed_products import embed_products
from api.retrieval.hybrid import HybridRetriever, hybrid_factory
from api.search_eval.__main__ import main
from api.search_eval.retriever import RETRIEVERS


class Leg:
    """A leg with a fixed ranking; records what it was asked for."""

    def __init__(self, ranking: list[int]) -> None:
        self.ranking, self.asked, self.config = ranking, [], {}

    def search(self, query: str, k: int) -> list[int]:
        self.asked.append((query, k))
        return self.ranking[:k]


def _ranking(at: dict[int, int], filler: int) -> list[int]:
    """100 ids: the given product at each given rank, unrelated filler ids elsewhere."""
    return [at.get(rank, filler + rank) for rank in range(1, 101)]


A, B, C, D = 1, 2, 3, 4


@pytest.mark.parametrize(
    ("bm25", "vector", "expected"),
    [  # 35, 36
        pytest.param([A, B, C], [C, A, D], [A, C, B, D], id="worked_example"),
        pytest.param([B], [A, C], [A, B, C], id="one_leg"),
        pytest.param([9, 7], [7, 9], [7, 9], id="ties"),
        pytest.param([], [C, A, B], [C, A, B], id="empty_leg"),
    ],
)
def test_rrf(bm25: list[int], vector: list[int], expected: list[int]) -> None:
    assert HybridRetriever(Leg(bm25), Leg(vector)).search("q", 20) == expected


def test_rrf_exact_tie() -> None:
    # 1/72 + 1/88 == 1/66 + 1/99, but as floats the second sum is larger in the last bit.
    bm25 = Leg(_ranking({12: 1, 6: 2}, filler=1000))
    vector = Leg(_ranking({28: 1, 39: 2}, filler=2000))
    ids = HybridRetriever(bm25, vector).search("q", 200)
    assert ids.index(1) + 1 == ids.index(2)


def test_hybrid_depth() -> None:  # 37
    bm25, vector = Leg(list(range(150))), Leg(list(range(75, 225)))
    ids = HybridRetriever(bm25, vector).search("sofa", 20)
    assert bm25.asked == vector.asked == [("sofa", 100)]
    assert len(ids) == len(set(ids)) == 20
    assert HybridRetriever(bm25, vector).search("sofa", 0) == []


@pytest.mark.parametrize("name", ["bm25", "vector", "hybrid"])
def test_registry_names(  # 38
    name: str, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    assert sorted(RETRIEVERS) == ["bm25", "hybrid", "vector"]
    # An empty data dir: the CLI gets past the name check and stops at the files.
    assert main(["--retriever", name, "--data", str(tmp_path)]) == 1
    assert capsys.readouterr().err.startswith("error: data file not found")


def test_hybrid_factory(migrated_db: Engine, tmp_path: Path) -> None:
    insert = text(
        "INSERT INTO products (product_id, name, features_raw) VALUES (:id, :name, '')"
    )
    names = ["grey linen sofa", "blue velvet sofa", "oak dining chair"]
    with migrated_db.begin() as conn:
        conn.execute(insert, [{"id": i, "name": n} for i, n in enumerate(names, 1)])
    cache, fake = tmp_path / "c.sqlite", FakeEmbedder()
    with closing(VectorCache(cache)) as c:
        embed_products(migrated_db, FakeEmbedder(), c)
    with closing(hybrid_factory(migrated_db, embedder=fake, cache_path=cache)) as r:
        assert r.search("blue velvet sofa", 2) == [2, 1]
    assert RETRIEVERS["hybrid"] is hybrid_factory
    assert len(fake.calls) == 1  # the injected embedder and cache were used
    assert (r.config["rrf_k"], r.config["depth"]) == (60, 100)
    assert r.config["bm25"]["method"] == "lucene"
    assert r.config["vector"]["model"] == "fake-bow"
