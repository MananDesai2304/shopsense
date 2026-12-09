"""Spec 006a, criteria 22-26. No network or database: FakeEmbedder, cache in tmp_path."""

import math
import sqlite3
from contextlib import closing
from pathlib import Path
from types import SimpleNamespace

import numpy as np
import pytest
from fakes import FakeEmbedder

from api.embeddings.cache import VectorCache
from api.embeddings.embed import DIMS, CacheOnlyEmbedder, EmbeddingError, embed_texts
from api.embeddings.text import TEXT_FIELDS, document_text, product_key, query_text
from api.retrieval.bm25 import FIELDS


def _items(n: int) -> list[tuple[str, str]]:
    return [(product_key(i), f"title: item {i} | text: oak") for i in range(n)]


def _rows_in(path: Path) -> int:
    with closing(sqlite3.connect(path)) as conn:
        return conn.execute("SELECT count(*) FROM vectors").fetchone()[0]


def test_embedding_text() -> None:  # 22
    row = {"name": "Sofa", "product_class": "Sofas"}
    row |= {"category_hierarchy": "Furniture / Living", "description": "a blue sofa"}
    assert (
        document_text(row) == "title: Sofa | text: Sofas Furniture / Living a blue sofa"
    )
    sparse = {**row, "product_class": None, "description": None}
    assert document_text(sparse) == "title: Sofa | text: Furniture / Living"
    assert document_text({**row, "name": ""}).startswith("title: none | text: Sofas")
    assert query_text("sofa") == "task: search result | query: sofa"
    assert ("name", *TEXT_FIELDS) == FIELDS  # same four fields as BM25


def test_cache_hits_and_misses(tmp_path: Path) -> None:  # 23
    items, fake = _items(3), FakeEmbedder()
    with closing(VectorCache(tmp_path / "c.sqlite")) as cache:
        first = embed_texts(fake, cache, items)
        assert fake.calls == [[t for _, t in items]]
        second = embed_texts(fake, cache, items)
        assert len(fake.calls) == 1
        assert all(np.array_equal(a, b) for a, b in zip(first, second))
        changed = [items[0], (items[1][0], "title: item 1 | text: walnut"), items[2]]
        third = embed_texts(fake, cache, changed)
    assert fake.calls[1:] == [["title: item 1 | text: walnut"]]
    assert np.array_equal(third[0], first[0]) and not np.array_equal(third[1], first[1])


def test_chunking(tmp_path: Path) -> None:  # 24
    path, cached_at_call = tmp_path / "c.sqlite", []

    class Recording(FakeEmbedder):
        def embed(self, texts: list[str]) -> list[list[float]]:
            cached_at_call.append(_rows_in(path))
            return super().embed(texts)

    fake = Recording()
    with closing(VectorCache(path)) as cache:
        embed_texts(fake, cache, _items(250))
    assert [len(c) for c in fake.calls] == [100, 100, 50]
    assert cached_at_call == [0, 100, 200]  # each chunk committed before the next


def test_vectors_checked_and_normalised(tmp_path: Path) -> None:  # 25
    path, items = tmp_path / "c.sqlite", _items(2)
    with closing(VectorCache(path)) as cache:
        vectors = embed_texts(FakeEmbedder(), cache, items)
    with closing(
        VectorCache(path)
    ) as reopened:  # read back from disk, no embedder call
        stored = embed_texts(CacheOnlyEmbedder("fake-bow"), reopened, items)
    for v in vectors + stored:
        assert v.dtype == np.float32 and v.shape == (DIMS,)
        assert abs(float(np.linalg.norm(v)) - 1.0) < 1e-6
    assert all(np.array_equal(a, b) for a, b in zip(vectors, stored))


@pytest.mark.parametrize(
    ("vectors", "match"),
    [
        ([[1.0] * 10], "shape"),
        ([[0.0] * DIMS], "all zeros"),
        ([[math.nan] + [1.0] * (DIMS - 1)], "NaN"),
        ([], "got 0 vectors for 1 texts"),
    ],
    ids=["wrong_length", "zeros", "nan", "count_mismatch"],
)
def test_bad_vectors_raise(tmp_path: Path, vectors: list, match: str) -> None:  # 25
    stub = SimpleNamespace(model="stub", dims=DIMS, embed=lambda texts: vectors)
    path = tmp_path / "c.sqlite"
    with closing(VectorCache(path)) as cache, pytest.raises(EmbeddingError) as exc:
        embed_texts(stub, cache, [("product:7", "title: x | text: y")])
    assert match in str(exc.value) and "product:7" in str(exc.value)
    assert _rows_in(path) == 0


def test_cache_resume(tmp_path: Path) -> None:  # 26
    path, items = tmp_path / "c.sqlite", _items(10)

    class FailsOnThird(FakeEmbedder):
        def embed(self, texts: list[str]) -> list[list[float]]:
            if len(self.calls) == 2:
                raise RuntimeError("503 from the embedding API")
            return super().embed(texts)

    with closing(VectorCache(path)) as cache, pytest.raises(RuntimeError, match="503"):
        embed_texts(FailsOnThird(), cache, items, chunk_size=2)
    assert _rows_in(path) == 4  # chunks 1 and 2 survived the crash

    fake = FakeEmbedder()
    with closing(VectorCache(path)) as cache:
        assert len(embed_texts(fake, cache, items, chunk_size=2)) == 10
    assert fake.calls == [[t for _, t in items[i : i + 2]] for i in (4, 6, 8)]

    with closing(VectorCache(path)) as cache, pytest.raises(EmbeddingError) as exc:
        embed_texts(CacheOnlyEmbedder("fake-bow"), cache, _items(11))  # one miss
    assert "1 texts are not in the embedding cache" in str(exc.value)
    assert "embed_products" in str(exc.value)
