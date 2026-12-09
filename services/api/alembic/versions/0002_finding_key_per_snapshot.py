"""finding key is (id, snapshot_id)

OQ-6: finding IDs are unique within a snapshot, so a re-check on a new snapshot can keep an ID.
evidence, review and conflict now reference a finding by (id, snapshot_id).

Revision ID: 0002
Revises: 0001
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0002"
down_revision: str | None = "0001"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

# DDL only. The finding guard from 0001, with the review lookup parameterised.
FINDING_GUARD = """
CREATE OR REPLACE FUNCTION finding_guard() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
  IF TG_OP = 'INSERT' THEN
    IF NEW.status <> 'Candidate' THEN
      RAISE EXCEPTION 'a new finding must have status Candidate'
        USING ERRCODE = 'integrity_constraint_violation';
    END IF;
    RETURN NEW;
  END IF;
  IF TG_OP = 'DELETE' THEN
    IF pg_trigger_depth() > 1 THEN
      RETURN OLD;
    END IF;
    RAISE EXCEPTION 'finding is append-only: DELETE refused'
      USING ERRCODE = 'integrity_constraint_violation';
  END IF;
  IF (to_jsonb(NEW) - 'status' - 'flags') IS DISTINCT FROM (to_jsonb(OLD) - 'status' - 'flags') THEN
    RAISE EXCEPTION 'finding claim, confidence and evidence are immutable'
      USING ERRCODE = 'integrity_constraint_violation';
  END IF;
  IF NEW.status = 'Verified' AND OLD.status <> 'Verified' AND NOT EXISTS (
    SELECT 1 FROM review WHERE finding_id = NEW.id AND decision = 'verified' __SNAPSHOT_MATCH__
  ) THEN
    RAISE EXCEPTION 'Verified requires a review row with decision verified'
      USING ERRCODE = 'integrity_constraint_violation';
  END IF;
  RETURN NEW;
END $$;
"""

CASCADE = "CASCADE"


def _composite_fk(table: str, name: str, column: str) -> None:
    op.create_foreign_key(
        name,
        table,
        "finding",
        [column, "snapshot_id"],
        ["id", "snapshot_id"],
        ondelete=CASCADE,
    )


def upgrade() -> None:
    op.drop_constraint("fk_conflict_finding_a_finding", "conflict", type_="foreignkey")
    op.drop_constraint("fk_conflict_finding_b_finding", "conflict", type_="foreignkey")
    op.drop_constraint("fk_evidence_finding_id_finding", "evidence", type_="foreignkey")
    op.drop_constraint("fk_review_finding_id_finding", "review", type_="foreignkey")

    # Backfill snapshot_id from the parent finding. The append-only triggers must be off for the
    # one-off UPDATE; they are switched back on in the same transaction.
    for table in ("evidence", "review"):
        op.execute(f"ALTER TABLE {table} DISABLE TRIGGER {table}_append_only")
        op.add_column(table, sa.Column("snapshot_id", sa.Text(), nullable=True))
        child = sa.table(table, sa.column("snapshot_id"), sa.column("finding_id"))
        parent = sa.table("finding", sa.column("id"), sa.column("snapshot_id"))
        op.execute(
            sa.update(child)
            .values(snapshot_id=parent.c.snapshot_id)
            .where(parent.c.id == child.c.finding_id)
        )
        op.alter_column(table, "snapshot_id", nullable=False)
        op.execute(f"ALTER TABLE {table} ENABLE TRIGGER {table}_append_only")

    op.drop_constraint("pk_finding", "finding", type_="primary")
    op.create_primary_key("pk_finding", "finding", ["id", "snapshot_id"])

    op.drop_constraint("uq_evidence_finding_id_ordinal", "evidence", type_="unique")
    op.create_unique_constraint(
        "uq_evidence_finding_id_snapshot_id_ordinal",
        "evidence",
        ["finding_id", "snapshot_id", "ordinal"],
    )
    _composite_fk("evidence", "fk_evidence_finding_id_snapshot_id_finding", "finding_id")
    _composite_fk("review", "fk_review_finding_id_snapshot_id_finding", "finding_id")
    _composite_fk("conflict", "fk_conflict_finding_a_snapshot_id_finding", "finding_a")
    _composite_fk("conflict", "fk_conflict_finding_b_snapshot_id_finding", "finding_b")

    op.execute(FINDING_GUARD.replace("__SNAPSHOT_MATCH__", "AND snapshot_id = NEW.snapshot_id"))


def downgrade() -> None:
    # Fails if the same finding ID now exists in two snapshots; that data cannot fit the old key.
    op.execute(FINDING_GUARD.replace("__SNAPSHOT_MATCH__", ""))

    op.drop_constraint("fk_conflict_finding_b_snapshot_id_finding", "conflict", type_="foreignkey")
    op.drop_constraint("fk_conflict_finding_a_snapshot_id_finding", "conflict", type_="foreignkey")
    op.drop_constraint("fk_review_finding_id_snapshot_id_finding", "review", type_="foreignkey")
    op.drop_constraint("fk_evidence_finding_id_snapshot_id_finding", "evidence", type_="foreignkey")
    op.drop_constraint("uq_evidence_finding_id_snapshot_id_ordinal", "evidence", type_="unique")
    op.create_unique_constraint(
        "uq_evidence_finding_id_ordinal", "evidence", ["finding_id", "ordinal"]
    )

    op.drop_constraint("pk_finding", "finding", type_="primary")
    op.create_primary_key("pk_finding", "finding", ["id"])

    for table in ("evidence", "review"):
        op.drop_column(table, "snapshot_id")
    op.create_foreign_key(
        "fk_evidence_finding_id_finding",
        "evidence",
        "finding",
        ["finding_id"],
        ["id"],
        ondelete=CASCADE,
    )
    op.create_foreign_key(
        "fk_review_finding_id_finding",
        "review",
        "finding",
        ["finding_id"],
        ["id"],
        ondelete=CASCADE,
    )
    op.create_foreign_key(
        "fk_conflict_finding_a_finding",
        "conflict",
        "finding",
        ["finding_a"],
        ["id"],
        ondelete=CASCADE,
    )
    op.create_foreign_key(
        "fk_conflict_finding_b_finding",
        "conflict",
        "finding",
        ["finding_b"],
        ["id"],
        ondelete=CASCADE,
    )
