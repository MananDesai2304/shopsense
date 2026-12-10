"""Add products.embedding, a pgvector column with an HNSW cosine index (spec 006).

Revision ID: 0002
Revises: 0001
Create Date: 2026-12-10

"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from pgvector.sqlalchemy import Vector

revision: str = "0002"
down_revision: str | Sequence[str] | None = "0001"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

# Fixed here, not imported: a migration must not change when app code does.
# HNSW on `vector` indexes at most 2,000 dimensions, so 1536, not the model's full 3072.
DIMS = 1536


def upgrade() -> None:
    op.execute("CREATE EXTENSION IF NOT EXISTS vector")
    # Nullable until embed_products fills it.
    op.add_column("products", sa.Column("embedding", Vector(DIMS), nullable=True))
    # pgvector defaults: m=16, ef_construction=64.
    op.create_index(
        "products_embedding_hnsw",
        "products",
        ["embedding"],
        postgresql_using="hnsw",
        postgresql_ops={"embedding": "vector_cosine_ops"},
    )


def downgrade() -> None:
    # The extension stays: other objects may use it.
    op.drop_index("products_embedding_hnsw", table_name="products")
    op.drop_column("products", "embedding")
