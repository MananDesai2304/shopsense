"""The exact strings embedded, and their cache keys (spec 006). gemini-embedding-2 takes no
task_type, so texts carry Google's documented retrieval prefixes, hashed and embedded as is."""

from collections.abc import Mapping
from typing import Any

# With "name" as the title, the same four fields as BM25 (api.retrieval.bm25.FIELDS).
TEXT_FIELDS = ("product_class", "category_hierarchy", "description")
QUERY_KEY = "query"


def document_text(row: Mapping[str, Any]) -> str:
    """`title: {name} | text: {fields}`. NULL fields are skipped; an empty name is `none`."""
    body = " ".join(row[f] for f in TEXT_FIELDS if row[f])
    return f"title: {row['name'] or 'none'} | text: {body}"


def query_text(query: str) -> str:
    return f"task: search result | query: {query}"


def product_key(product_id: int) -> str:
    return f"product:{product_id}"
