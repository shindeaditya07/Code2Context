"""file.encoding

OQ-7: the encoding each file was decoded with is stored, so a later decoder change cannot alter the
hash or the snapshot_id of an existing snapshot. Rows ingested before this migration have NULL;
snapshots hashed under the old decoder must be re-ingested (new snapshot_id).

Revision ID: 0003
Revises: 0002
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0003"
down_revision: str | None = "0002"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column("file", sa.Column("encoding", sa.Text(), nullable=True))
    op.create_check_constraint(
        op.f("ck_file_encoding"),
        "file",
        "encoding IS NULL OR encoding IN ('utf-8', 'cp1252', 'latin-1')",
    )


def downgrade() -> None:
    op.drop_constraint(op.f("ck_file_encoding"), "file", type_="check")
    op.drop_column("file", "encoding")
