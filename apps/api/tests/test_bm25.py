"""Spec 005c: the BM25 retriever on a tiny in-memory corpus. Criterion numbers refer to the spec.

No database: the retriever is built from rows directly, not through the factory.
"""

import pytest

from api.retrieval.bm25 import BM25Retriever
from api.search_eval.retriever import RETRIEVERS

KEYS = ("product_id", "name", "product_class", "category_hierarchy", "description")


def _rows(*values: tuple) -> list[dict]:
    return [dict(zip(KEYS, v, strict=True)) for v in values]


CORPUS = _rows(
    (1, "grey linen sofa", "Sofas", "Living Room / Sofas", "A sofa in grey linen."),
    (2, "blue velvet sofa", "Sofas", "Living Room / Sofas", "Plush and soft."),
    (3, "oak dining chair", "Dining Chairs", "Dining", None),
    (4, "brass floor lamp", "Floor Lamps", None, "Reading lamp, walnut base."),
    (5, "wool area rug", None, "Rugs / Area Rugs", "Hand-tufted wool."),
)
CORPUS[4]["features"] = "material : mahogany"  # a column the retriever must ignore


@pytest.fixture(scope="module")
def bm25() -> BM25Retriever:
    return BM25Retriever(CORPUS)


def test_bm25_ranks(bm25: BM25Retriever) -> None:  # 16
    assert bm25.search("blue velvet sofa", 5)[0] == 2
    assert bm25.search("sofa", 1) == [1]  # k honoured: 2 sofas match
    every = bm25.search("sofa lamp rug chair", 5)
    assert sorted(every) == [1, 2, 3, 4, 5]  # distinct ids
    assert len(bm25.search("sofa lamp rug chair", 3)) == 3
    assert bm25.search("trampoline", 5) == []
    assert bm25.search("the and of", 5) == []  # stopwords only


def test_bm25_stems(bm25: BM25Retriever) -> None:  # 17
    assert bm25.search("chairs", 5) == [3]


def test_bm25_fields(bm25: BM25Retriever) -> None:  # 18
    assert bm25.search("walnut", 5) == [4]  # description is indexed
    assert bm25.search("mahogany", 5) == []  # features is not


def test_bm25_deterministic(bm25: BM25Retriever) -> None:  # 19
    twins = _rows(
        (9, "teak stool", None, None, None), (7, "teak stool", None, None, None)
    )
    with_twins = BM25Retriever(twins + CORPUS)
    assert with_twins.search("teak stool", 5) == [7, 9]
    assert BM25Retriever(CORPUS).search("sofa rug", 5) == bm25.search("sofa rug", 5)


def test_bm25_registered(bm25: BM25Retriever) -> None:
    assert "bm25" in RETRIEVERS
    assert bm25.config["method"] == "lucene"
    assert (bm25.config["k1"], bm25.config["b"]) == (1.5, 0.75)
