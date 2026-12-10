"""Spec 006c, criterion 30: embed_products with FakeEmbedder. Needs Docker (testcontainers).

The fixture is the 8-row products_sample.tsv, loaded with the real loader. No test reaches
Google: the dry run uses CacheOnlyEmbedder, and the no_google guard blocks genai.Client.
"""

import re
import sqlite3
from contextlib import closing
from pathlib import Path

import pytest
from fakes import FakeEmbedder
from sqlalchemy import Engine, text

from api.catalog.load_products import load_products
from api.embeddings.cache import VectorCache
from api.embeddings.embed_products import embed_products, main

FIXTURE = Path(__file__).parent / "fixtures" / "products_sample.tsv"
N = 8  # products in the fixture


@pytest.fixture
def products(migrated_db: Engine) -> Engine:
    load_products(FIXTURE, migrated_db, out=lambda _: None)
    return migrated_db


def _embeddings(engine: Engine) -> dict[int, tuple[str | None, float | None]]:
    """product_id -> (embedding as text, its L2 norm), both None when not embedded."""
    sql = "SELECT product_id, embedding::text, vector_norm(embedding) FROM products"
    with engine.connect() as conn:
        return {pid: (v, norm) for pid, v, norm in conn.execute(text(sql))}


def test_embed_products(products: Engine, tmp_path: Path) -> None:  # 30
    fake = FakeEmbedder()
    with closing(VectorCache(tmp_path / "c.sqlite")) as cache:
        first = embed_products(products, fake, cache)
        written = _embeddings(products)
        second = embed_products(products, fake, cache)

    assert (first.products, first.cached, first.embedded) == (N, 0, N)
    assert first.est_tokens > 0
    assert [len(call) for call in fake.calls] == [N]  # the second run made no call
    assert len(written) == N
    assert all(
        v is not None and norm == pytest.approx(1, abs=1e-6)
        for v, norm in written.values()
    )

    assert (second.products, second.cached, second.embedded, second.est_tokens) == (
        N,
        N,
        0,
        0,
    )
    assert _embeddings(products) == written  # same values written again


def test_embed_products_dry_run(
    products: Engine, postgres_url: str, tmp_path: Path, monkeypatch, capsys
) -> None:  # 30
    monkeypatch.setenv("DATABASE_URL", postgres_url)
    cache_path = tmp_path / "c.sqlite"

    # CacheOnlyEmbedder raises on any call and the guard blocks a real client: exit 0 = no call.
    assert main(["--dry-run", "--cache", str(cache_path)]) == 0

    out = capsys.readouterr().out
    assert re.search(
        rf"products {N} +cached 0 +to embed {N} +est\. tokens \d+\.\dM", out
    )
    assert all(v == (None, None) for v in _embeddings(products).values())
    with closing(sqlite3.connect(cache_path)) as conn:
        assert conn.execute("SELECT count(*) FROM vectors").fetchone()[0] == 0


def test_embed_products_needs_project(postgres_url: str, monkeypatch, capsys) -> None:
    monkeypatch.setenv(
        "DATABASE_URL", postgres_url
    )  # GOOGLE_CLOUD_PROJECT: unset by no_google
    assert main([]) == 1
    assert "GOOGLE_CLOUD_PROJECT is not set" in capsys.readouterr().err
