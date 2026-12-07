"""BM25 baseline retriever over the product text (spec 005c).

Lucene BM25 from bm25s (k1=1.5, b=0.75) over name, product_class, category_hierarchy and
description, joined with spaces. Lowercase, English stopwords, English Snowball stemming.
Equal scores rank by product_id ascending, so runs are deterministic.
"""

from collections.abc import Iterable, Mapping
from typing import Any

import bm25s
import numpy as np
import Stemmer
from sqlalchemy import Engine, text

FIELDS = ("name", "product_class", "category_hierarchy", "description")

# A products row: product_id plus at least FIELDS (None allowed). Other keys are ignored.
type ProductRow = Mapping[str, Any]


class BM25Retriever:
    name = "bm25"

    def __init__(self, rows: Iterable[ProductRow], k1: float = 1.5, b: float = 0.75):
        rows = sorted(
            rows, key=lambda r: r["product_id"]
        )  # index position order == product_id order
        self.config: dict[str, Any] = {
            "library": f"bm25s {bm25s.__version__}",
            "method": "lucene",
            "k1": k1,
            "b": b,
            "fields": list(FIELDS),
            "stopwords": "en",
            "stemmer": "english (PyStemmer)",
        }
        self._ids = np.array([r["product_id"] for r in rows], dtype=np.int64)
        self._stemmer = Stemmer.Stemmer("english")
        docs = [" ".join(r[f] for f in FIELDS if r[f]) for r in rows]
        self._bm25 = bm25s.BM25(method="lucene", k1=k1, b=b)
        self._bm25.index(self._tokenize(docs, return_ids=True), show_progress=False)

    def search(self, query: str, k: int) -> list[int]:
        """At most k distinct product_ids with a positive score, best first."""
        tokens = [t for t in self._tokenize([query], return_ids=False)[0] if t]
        token_ids = self._bm25.get_tokens_ids(tokens)
        if not token_ids or k <= 0:
            return []
        scores = self._bm25.get_scores_from_ids(token_ids)
        hits = np.flatnonzero(scores > 0)
        # Stable sort over ascending positions keeps ties in product_id order.
        best = hits[np.argsort(-scores[hits], kind="stable")][:k]
        return self._ids[best].tolist()

    def _tokenize(self, texts: list[str], return_ids: bool) -> Any:
        return bm25s.tokenize(
            texts,
            stopwords="en",
            stemmer=self._stemmer,
            return_ids=return_ids,
            show_progress=False,
        )


def bm25_factory(engine: Engine) -> BM25Retriever:
    """Read the indexed fields of every product and build the index once."""
    columns = ", ".join(("product_id", *FIELDS))
    with engine.connect() as conn:
        rows = conn.execute(text(f"SELECT {columns} FROM products")).mappings().all()
    return BM25Retriever(rows)
