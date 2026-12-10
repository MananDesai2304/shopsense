"""Fill products.embedding (spec 006c). Only texts missing from the cache are sent to Google.

Run: uv run --env-file .env --package api python -m api.embeddings.embed_products
         [--dry-run] [--cache PATH]

--dry-run prints the count and the estimated tokens and cost. It builds no Google client and
writes nothing to the database.
"""

import argparse
import hashlib
import os
import sqlite3
import sys
import time
from contextlib import closing
from pathlib import Path
from typing import NamedTuple

from google.auth.exceptions import GoogleAuthError
from google.genai.errors import APIError
from pgvector.sqlalchemy import Vector
from sqlalchemy import Engine, bindparam, create_engine, text
from sqlalchemy.exc import SQLAlchemyError

from api.embeddings.cache import VectorCache
from api.embeddings.embed import (
    DIMS,
    CacheOnlyEmbedder,
    Embedder,
    EmbeddingError,
    embed_texts,
)
from api.embeddings.text import TEXT_FIELDS, document_text, product_key
from api.embeddings.vertex import MODEL, VertexEmbedder

# Gemini API price; check Cloud Billing for the real Vertex charge.
USD_PER_M_TOKENS = 0.20
CHARS_PER_TOKEN = 4
WRITE_BATCH = 1000

SELECT = text(
    f"SELECT product_id, name, {', '.join(TEXT_FIELDS)} FROM products ORDER BY product_id"
)
UPDATE = text(
    "UPDATE products SET embedding = :embedding WHERE product_id = :product_id"
).bindparams(bindparam("embedding", type_=Vector(DIMS)))


class EmbedResult(NamedTuple):
    products: int
    cached: int
    embedded: int  # one embed_content call each
    est_tokens: int  # of the embedded texts
    seconds: float


def embed_products(
    engine: Engine, embedder: Embedder, cache: VectorCache, *, dry_run: bool = False
) -> EmbedResult:
    """Embed every product missing from the cache, then write all vectors in one transaction."""
    started = time.perf_counter()
    with engine.connect() as conn:
        rows = [dict(r._mapping) for r in conn.execute(SELECT)]
    items = [(product_key(r["product_id"]), document_text(r)) for r in rows]
    missing = [
        t
        for k, t in items
        if cache.get(embedder.model, embedder.dims, k, _sha(t)) is None
    ]
    est_tokens = sum(len(t) for t in missing) // CHARS_PER_TOKEN
    if not dry_run:
        vectors = embed_texts(embedder, cache, items)
        params = [
            {"product_id": r["product_id"], "embedding": v}
            for r, v in zip(rows, vectors, strict=True)
        ]
        with engine.begin() as conn:
            for start in range(0, len(params), WRITE_BATCH):
                conn.execute(UPDATE, params[start : start + WRITE_BATCH])
    seconds = time.perf_counter() - started
    embedded = 0 if dry_run else len(missing)
    return EmbedResult(
        len(rows), len(rows) - len(missing), embedded, est_tokens, seconds
    )


def _sha(text_: str) -> str:  # the cache key's hash, as embed_texts computes it
    return hashlib.sha256(text_.encode()).hexdigest()


def main(argv: list[str] | None = None) -> int:
    root = next(p for p in Path(__file__).resolve().parents if (p / "uv.lock").exists())
    parser = argparse.ArgumentParser(prog="python -m api.embeddings.embed_products")
    parser.add_argument("--dry-run", action="store_true")
    parser.add_argument(
        "--cache", type=Path, default=root / "data" / "embeddings" / "cache.sqlite"
    )
    args = parser.parse_args(argv)
    if not (url := os.environ.get("DATABASE_URL")):
        return _fail("DATABASE_URL is not set; see .env.example")
    if not args.dry_run and not os.environ.get("GOOGLE_CLOUD_PROJECT"):
        return _fail("GOOGLE_CLOUD_PROJECT is not set; see .env.example")
    engine = create_engine(url)
    try:
        # A dry run's embedder raises if called, so it cannot reach Google.
        embedder = CacheOnlyEmbedder(MODEL) if args.dry_run else VertexEmbedder()
        with closing(VectorCache(args.cache)) as cache:
            r = embed_products(engine, embedder, cache, dry_run=args.dry_run)
    # No ADC, a refused or exhausted call, a bad vector, the database, the cache file.
    except (
        GoogleAuthError,
        APIError,
        EmbeddingError,
        SQLAlchemyError,
        sqlite3.Error,
        OSError,
    ) as exc:
        return _fail(f"{type(exc).__name__}: {exc}")
    finally:
        engine.dispose()
    cost = r.est_tokens / 1e6 * USD_PER_M_TOKENS
    tokens = f"est. tokens {r.est_tokens / 1e6:.1f}M   est. cost ${cost:.2f}"
    if args.dry_run:
        to_embed = r.products - r.cached
        print(
            f"products {r.products}   cached {r.cached}   to embed {to_embed}   {tokens}"
        )
        print("dry run: no embedding calls, nothing written")
    else:
        counts = f"cached {r.cached}   embedded {r.embedded}   calls {r.embedded}"
        print(f"products {r.products}   {counts}   {tokens}   {r.seconds:.1f}s")
    return 0


def _fail(message: str) -> int:
    print(f"error: {message}", file=sys.stderr)
    return 1


if __name__ == "__main__":
    sys.exit(main())
