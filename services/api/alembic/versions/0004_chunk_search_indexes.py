"""chunk search: full-text column and indexes

Build-plan 2.2. A generated tsvector over symbol and text (GIN), an HNSW cosine index on the
embedding, and a btree on snapshot_id so every search can be scoped to one snapshot (spec 12).

Revision ID: 0004
Revises: 0003
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import TSVECTOR

revision: str = "0004"
down_revision: str | None = "0003"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

# Copied, not imported, so the migration never changes when the model does. Camel case, '.' and '_'
# are split into words, otherwise "OrderService.cancel" is one token and "cancel" finds nothing.
TSV_EXPRESSION = (
    "to_tsvector('simple', translate(regexp_replace(coalesce(symbol, '') || ' ' || text, "
    r"'([a-z0-9])([A-Z])', '\1 \2', 'g'), '._', '  '))"
)


def upgrade() -> None:
    op.add_column(
        "chunk",
        sa.Column(
            "tsv",
            TSVECTOR(),
            sa.Computed(TSV_EXPRESSION, persisted=True),
            nullable=True,
        ),
    )
    op.create_index(op.f("ix_chunk_snapshot_id"), "chunk", ["snapshot_id"])
    op.create_index(op.f("ix_chunk_tsv"), "chunk", ["tsv"], postgresql_using="gin")
    op.create_index(
        op.f("ix_chunk_embedding"),
        "chunk",
        ["embedding"],
        postgresql_using="hnsw",
        postgresql_ops={"embedding": "vector_cosine_ops"},
    )


def downgrade() -> None:
    op.drop_index(op.f("ix_chunk_embedding"), table_name="chunk")
    op.drop_index(op.f("ix_chunk_tsv"), table_name="chunk")
    op.drop_index(op.f("ix_chunk_snapshot_id"), table_name="chunk")
    op.drop_column("chunk", "tsv")
