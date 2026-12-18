"""Spec 006d, criteria 31-34: the vector retriever. Needs Docker (testcontainers).

Products are inserted directly, then embedded with FakeEmbedder through embed_products, as the
real run does with Vertex. No test reaches Google: the no_google guard blocks genai.Client.
"""

import random
from collections.abc import Iterator
from contextlib import closing
from pathlib import Path

import pytest
from fakes import FakeEmbedder
from pgvector.sqlalchemy import Vector
from sqlalchemy import Engine, bindparam, create_engine, event, text

from api.embeddings.cache import VectorCache
from api.embeddings.embed import DIMS
from api.embeddings.embed_products import embed_products
from api.embeddings.text import query_text
from api.retrieval import vector as vector_module
from api.retrieval.vector import (
    EF_SEARCH,
    SEARCH,
    MissingEmbeddingsError,
    VectorRetriever,
    vector_factory,
)
from api.search_eval.retriever import RETRIEVERS

CORPUS = [  # (product_id, name, product_class, category_hierarchy, description)
    (1, "grey linen sofa", "Sofas", "Living Room / Sofas", "A sofa in grey linen."),
    (2, "blue velvet sofa", "Sofas", "Living Room / Sofas", "Plush and soft."),
    (3, "oak dining chair", "Dining Chairs", "Dining", None),
    (4, "brass floor lamp", "Floor Lamps", None, "Reading lamp, walnut base."),
    (5, "wool area rug", None, "Rugs / Area Rugs", "Hand-tufted wool."),
]
VOCAB = [f"word{n}" for n in range(30)]
PGVECTOR_VERSION = text("SELECT extversion FROM pg_extension WHERE extname = 'vector'")
HAS_ITERATIVE_SCAN = text(
    "SELECT EXISTS (SELECT 1 FROM pg_settings WHERE name = 'hnsw.iterative_scan')"
)
EXPLAIN = text(f"EXPLAIN {SEARCH.text}").bindparams(bindparam("q", type_=Vector(DIMS)))
INSERT = text(
    "INSERT INTO products (product_id, name, product_class, category_hierarchy,"
    " description, features_raw) VALUES (:id, :name, :cls, :cat, :desc, '')"
)


def _insert(engine: Engine, rows: list[tuple]) -> None:
    keys = ("id", "name", "cls", "cat", "desc")
    with engine.begin() as conn:
        conn.execute(INSERT, [dict(zip(keys, r, strict=True)) for r in rows])


def _retriever(
    engine: Engine, rows: list[tuple], cache: Path, queries: FakeEmbedder | None = None
) -> VectorRetriever:
    """Insert and embed the rows, then build the retriever through the factory."""
    _insert(engine, rows)
    with closing(VectorCache(cache)) as c:
        embed_products(engine, FakeEmbedder(), c)
    return vector_factory(engine, embedder=queries or FakeEmbedder(), cache_path=cache)


@pytest.fixture
def vector(migrated_db: Engine, tmp_path: Path) -> Iterator[VectorRetriever]:
    with closing(_retriever(migrated_db, CORPUS, tmp_path / "c.sqlite")) as r:
        yield r


def test_vector_ranks(vector: VectorRetriever) -> None:  # 31
    assert vector.search("blue velvet sofa", 5)[0] == 2
    assert len(vector.search("blue velvet sofa", 2)) == 2  # k honoured
    every = vector.search("sofa", 5)
    assert sorted(every) == [1, 2, 3, 4, 5]  # distinct ids, the whole catalog
    assert vector.search("sofa", 0) == []
    assert RETRIEVERS["vector"] is vector_factory
    assert vector.config["query_text"] == "task: search result | query: {query}"
    assert (vector.config["distance"], vector.config["hnsw"]["ef_search"]) == (
        "cosine",
        200,
    )


def test_vector_query_cached(migrated_db: Engine, tmp_path: Path) -> None:
    fake = FakeEmbedder()
    with closing(_retriever(migrated_db, CORPUS, tmp_path / "c.sqlite", fake)) as r:
        r.search("blue velvet sofa", 5)
        r.search("blue velvet sofa", 5)  # a cache hit: no second call
    assert fake.calls == [[query_text("blue velvet sofa")]]


def test_vector_depth(
    migrated_db: Engine, postgres_url: str, tmp_path: Path
) -> None:  # 32
    # Varied texts: near-equal distances everywhere would leave the HNSW graph poorly linked.
    rng = random.Random(0)
    rows = [(i, " ".join(rng.sample(VOCAB, 4)), None, None, None) for i in range(150)]
    _insert(migrated_db, rows)
    with closing(VectorCache(tmp_path / "c.sqlite")) as c:
        embed_products(migrated_db, FakeEmbedder(), c)
    # No seq scan, so at 150 rows the planner should pick the HNSW index (EXPLAIN checks).
    no_seqscan = create_engine(
        postgres_url, connect_args={"options": "-c enable_seqscan=off"}
    )
    try:
        retriever = vector_factory(
            no_seqscan, embedder=FakeEmbedder(), cache_path=tmp_path / "c.sqlite"
        )
        with closing(retriever):
            ids = retriever.search("word1 word2", 100)
            q = FakeEmbedder.vector(query_text("word1 word2"))
            params = {"q": q, "k": 100}
            # The control sets the cap itself rather than trusting the server's defaults.
            with no_seqscan.begin() as conn:
                version = conn.execute(PGVECTOR_VERSION).scalar_one()
                conn.execute(text("SELECT '[1]'::vector"))  # load pgvector's settings
                conn.execute(text("SET LOCAL hnsw.ef_search = 40"))
                # Iterative scans (0.8+) go past ef_search; older servers lack the setting.
                if iterative := conn.execute(HAS_ITERATIVE_SCAN).scalar_one():
                    conn.execute(text("SET LOCAL hnsw.iterative_scan = off"))
                plan = "\n".join(conn.execute(EXPLAIN, params).scalars())
                capped = conn.execute(SEARCH, params).all()
    finally:
        no_seqscan.dispose()
    uses_hnsw = "products_embedding_hnsw" in plan
    print(
        f"pgvector {version}; HNSW index used: {uses_hnsw};"
        f" iterative_scan set off: {iterative}\n{plan}"
    )
    assert EF_SEARCH > 100
    assert len(ids) == len(set(ids)) == 100
    # The ef_search cap only exists on an HNSW scan. If the planner chose another plan (it is
    # free to, and pgvector versions cost the index differently), the control proves nothing.
    if uses_hnsw:
        assert len(capped) < 100  # about 40: ef_search = 200 is what lifts the cap


@pytest.mark.parametrize("listed", [True, False], ids=["listed", "not_listed"])
def test_vector_iterative_scan_off(
    migrated_db: Engine,
    postgres_url: str,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    listed: bool,
) -> None:
    if not listed:  # an older pgvector: pg_settings has no such row
        monkeypatch.setattr(vector_module, "HAS_ITERATIVE_SCAN", text("SELECT false"))
    cache = tmp_path / "c.sqlite"
    _retriever(migrated_db, CORPUS, cache).close()
    # A session default other than off, so only the retriever's own SET can turn it off.
    engine = create_engine(
        postgres_url,
        connect_args={"options": "-c hnsw.iterative_scan=relaxed_order"},
    )
    seen: list[str] = []

    @event.listens_for(engine, "before_cursor_execute")
    def spy(conn, cursor, statement, *_):
        if "<=>" in statement:  # the search, inside its transaction
            with conn.connection.cursor() as other:
                other.execute("SHOW hnsw.iterative_scan")
                seen.append(other.fetchone()[0])

    try:
        r = vector_factory(engine, embedder=FakeEmbedder(), cache_path=cache)
        with closing(r):
            engine.dispose()  # a new connection, which has not loaded pgvector yet
            assert r.search("blue velvet sofa", 5)[0] == 2
    finally:
        engine.dispose()
    assert seen == ["off" if listed else "relaxed_order"]


def test_vector_requires_embeddings(migrated_db: Engine) -> None:  # 33
    _insert(migrated_db, CORPUS)
    # Checked before the cache or a Google client is built: no_google would raise otherwise.
    with pytest.raises(MissingEmbeddingsError) as exc:
        vector_factory(migrated_db)
    message = str(exc.value)
    assert message.startswith("5 products have no embedding")
    assert "python -m api.embeddings.embed_products" in message


def test_vector_deterministic(migrated_db: Engine, tmp_path: Path) -> None:  # 34
    twins = [(9, "teak stool", None, None, None), (7, "teak stool", None, None, None)]
    with closing(_retriever(migrated_db, twins + CORPUS, tmp_path / "c.sqlite")) as r:
        first = r.search("teak stool", 7)
        assert first[:2] == [7, 9]  # equal distances: product_id ascending
        assert r.search("teak stool", 7) == first
