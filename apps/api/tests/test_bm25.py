"""Spec 005c: the BM25 retriever on a tiny in-memory corpus. Criterion numbers refer to the spec.

The unit tests need no database: the retriever is built from rows, not through the factory.
The full WANDS run (criterion 20) needs Docker and data/wands/; run it with -m wands.
"""

import subprocess
from pathlib import Path

import pytest
from sqlalchemy import Engine

from api.catalog.load_products import load_products
from api.retrieval.bm25 import BM25Retriever, bm25_factory
from api.search_eval.data import load_labels, load_queries
from api.search_eval.harness import run_eval
from api.search_eval.retriever import RETRIEVERS

ROOT = Path(__file__).parents[3]
WANDS = ROOT / "data" / "wands"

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


@pytest.mark.wands
def test_full_wands_eval(migrated_db: Engine, tmp_path: Path) -> None:  # 20
    files = [WANDS / name for name in ("product.csv", "query.csv", "label.csv")]
    if missing := [str(f) for f in files if not f.is_file()]:
        pytest.fail(
            f"missing {', '.join(missing)}; link the WANDS files to run -m wands"
        )
    load_products(files[0], migrated_db)
    queries, labels = load_queries(files[1]), load_labels(files[2])
    assert (len(queries), sum(map(len, labels.values()))) == (480, 231_873)

    summary = run_eval(bm25_factory(migrated_db), queries, labels, tmp_path).summary
    overall = summary["overall"]
    assert (overall["ndcg@10"]["n"], overall["recall@20"]["n"]) == (479, 379)
    written = sorted(p.name for p in tmp_path.iterdir())
    assert written == ["bm25.json", "bm25.summary.json"]
    # --no-index tests the .gitignore rules, whether or not the summary is tracked yet.
    paths = [f"evals/results/search/{name}" for name in written]
    git = ["git", "check-ignore", "--no-index", *paths]
    out = subprocess.run(git, cwd=ROOT, check=True, capture_output=True, text=True)
    assert out.stdout.split() == [paths[0]]
