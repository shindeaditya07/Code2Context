"""initial

Revision ID: 0001
Revises:
"""

from collections.abc import Sequence

import pgvector.sqlalchemy.vector
import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0001"
down_revision: str | None = None
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.execute("CREATE EXTENSION IF NOT EXISTS vector")
    op.create_table(
        "audit_log",
        sa.Column("audit_id", sa.BigInteger(), sa.Identity(always=False), nullable=False),
        sa.Column("project_id", sa.UUID(), nullable=False),
        sa.Column("at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("actor", sa.Text(), nullable=False),
        sa.Column("action", sa.Text(), nullable=False),
        sa.Column("snapshot_id", sa.Text(), nullable=True),
        sa.Column("detail", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.PrimaryKeyConstraint("audit_id", name=op.f("pk_audit_log")),
    )
    op.create_table(
        "snapshot",
        sa.Column("snapshot_id", sa.Text(), nullable=False),
        sa.Column("project_id", sa.UUID(), nullable=False),
        sa.Column("source_kind", sa.Text(), nullable=False),
        sa.Column("source_ref", sa.Text(), nullable=False),
        sa.Column("checksum", sa.Text(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("file_count", sa.Integer(), nullable=False),
        sa.Column("line_count", sa.Integer(), nullable=False),
        sa.Column("read_only_path", sa.Text(), nullable=False),
        sa.CheckConstraint(
            "snapshot_id ~ '^snap_[0-9a-f]{16}$'", name=op.f("ck_snapshot_id_format")
        ),
        sa.CheckConstraint(
            "source_kind IN ('local_path', 'archive', 'git_ref')",
            name=op.f("ck_snapshot_source_kind"),
        ),
        sa.CheckConstraint("file_count >= 0 AND line_count >= 0", name=op.f("ck_snapshot_counts")),
        sa.PrimaryKeyConstraint("snapshot_id", name=op.f("pk_snapshot")),
        sa.UniqueConstraint("project_id", "checksum", name=op.f("uq_snapshot_project_id_checksum")),
    )
    op.create_table(
        "file",
        sa.Column("snapshot_id", sa.Text(), nullable=False),
        sa.Column("path", sa.Text(), nullable=False),
        sa.Column("project_id", sa.UUID(), nullable=False),
        sa.Column("language", sa.Text(), nullable=True),
        sa.Column("line_count", sa.Integer(), nullable=False),
        sa.Column("content_hash", sa.Text(), nullable=False),
        sa.Column("excluded_reason", sa.Text(), nullable=True),
        sa.CheckConstraint(
            "content_hash ~ '^sha256:[0-9a-f]{64}$'", name=op.f("ck_file_hash_format")
        ),
        sa.CheckConstraint(
            "excluded_reason IS NULL OR excluded_reason IN ('binary', 'generated', 'minified', 'vendored', 'data_file', 'too_large')",
            name=op.f("ck_file_excluded_reason"),
        ),
        sa.CheckConstraint("line_count >= 0", name=op.f("ck_file_line_count")),
        sa.ForeignKeyConstraint(
            ["snapshot_id"],
            ["snapshot.snapshot_id"],
            name=op.f("fk_file_snapshot_id_snapshot"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("snapshot_id", "path", name=op.f("pk_file")),
    )
    op.create_table(
        "run",
        sa.Column("run_id", sa.UUID(), nullable=False),
        sa.Column("project_id", sa.UUID(), nullable=False),
        sa.Column("snapshot_id", sa.Text(), nullable=False),
        sa.Column("status", sa.Text(), nullable=False),
        sa.Column("budget", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("report", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
        sa.Column("rules_version", sa.Text(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("started_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("ended_at", sa.DateTime(timezone=True), nullable=True),
        sa.CheckConstraint(
            "status IN ('queued', 'running', 'completed', 'failed', 'incomplete', 'stopped_budget')",
            name=op.f("ck_run_status"),
        ),
        sa.ForeignKeyConstraint(
            ["snapshot_id"],
            ["snapshot.snapshot_id"],
            name=op.f("fk_run_snapshot_id_snapshot"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("run_id", name=op.f("pk_run")),
    )
    op.create_table(
        "agent_run",
        sa.Column("agent_run_id", sa.UUID(), nullable=False),
        sa.Column("run_id", sa.UUID(), nullable=False),
        sa.Column("project_id", sa.UUID(), nullable=False),
        sa.Column("agent", sa.Text(), nullable=False),
        sa.Column("agent_version", sa.Text(), nullable=False),
        sa.Column("prompt_hash", sa.Text(), nullable=False),
        sa.Column("model", sa.Text(), nullable=False),
        sa.Column("status", sa.Text(), nullable=False),
        sa.Column("coverage_pct", sa.Numeric(precision=5, scale=2), nullable=True),
        sa.Column("cost_inr", sa.Numeric(precision=14, scale=4), nullable=False),
        sa.Column("error_class", sa.Text(), nullable=True),
        sa.Column("started_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("ended_at", sa.DateTime(timezone=True), nullable=True),
        sa.CheckConstraint(
            "agent IN ('business_rules', 'database_discovery', 'integration', 'architecture', 'full_kt')",
            name=op.f("ck_agent_run_agent"),
        ),
        sa.CheckConstraint(
            "status IN ('pending', 'running', 'completed', 'failed', 'incomplete', 'stopped_budget')",
            name=op.f("ck_agent_run_status"),
        ),
        sa.CheckConstraint("cost_inr >= 0", name=op.f("ck_agent_run_cost")),
        sa.CheckConstraint(
            "coverage_pct IS NULL OR coverage_pct BETWEEN 0 AND 100",
            name=op.f("ck_agent_run_coverage"),
        ),
        sa.ForeignKeyConstraint(
            ["run_id"], ["run.run_id"], name=op.f("fk_agent_run_run_id_run"), ondelete="CASCADE"
        ),
        sa.PrimaryKeyConstraint("agent_run_id", name=op.f("pk_agent_run")),
    )
    op.create_table(
        "chunk",
        sa.Column("chunk_id", sa.UUID(), nullable=False),
        sa.Column("snapshot_id", sa.Text(), nullable=False),
        sa.Column("file_path", sa.Text(), nullable=False),
        sa.Column("project_id", sa.UUID(), nullable=False),
        sa.Column("kind", sa.Text(), nullable=False),
        sa.Column("symbol", sa.Text(), nullable=True),
        sa.Column("start_line", sa.Integer(), nullable=False),
        sa.Column("end_line", sa.Integer(), nullable=False),
        sa.Column("content_hash", sa.Text(), nullable=False),
        sa.Column("text", sa.Text(), nullable=False),
        sa.Column("embedding", pgvector.sqlalchemy.vector.VECTOR(dim=768), nullable=True),
        sa.CheckConstraint(
            "content_hash ~ '^sha256:[0-9a-f]{64}$'", name=op.f("ck_chunk_hash_format")
        ),
        sa.CheckConstraint(
            "kind IN ('class', 'method', 'function', 'sql_object', 'window')",
            name=op.f("ck_chunk_kind"),
        ),
        sa.CheckConstraint(
            "start_line >= 1 AND start_line <= end_line", name=op.f("ck_chunk_line_range")
        ),
        sa.ForeignKeyConstraint(
            ["snapshot_id", "file_path"],
            ["file.snapshot_id", "file.path"],
            name=op.f("fk_chunk_snapshot_id_file_path_file"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["snapshot_id"],
            ["snapshot.snapshot_id"],
            name=op.f("fk_chunk_snapshot_id_snapshot"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("chunk_id", name=op.f("pk_chunk")),
    )
    op.create_table(
        "jobs",
        sa.Column("job_id", sa.UUID(), nullable=False),
        sa.Column("project_id", sa.UUID(), nullable=False),
        sa.Column("run_id", sa.UUID(), nullable=True),
        sa.Column("kind", sa.Text(), nullable=False),
        sa.Column("status", sa.Text(), nullable=False),
        sa.Column("payload", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("attempts", sa.Integer(), nullable=False),
        sa.Column("locked_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("locked_by", sa.Text(), nullable=True),
        sa.Column("error", sa.Text(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint(
            "status IN ('queued', 'running', 'done', 'failed')", name=op.f("ck_jobs_status")
        ),
        sa.CheckConstraint("attempts >= 0", name=op.f("ck_jobs_attempts")),
        sa.ForeignKeyConstraint(
            ["run_id"], ["run.run_id"], name=op.f("fk_jobs_run_id_run"), ondelete="CASCADE"
        ),
        sa.PrimaryKeyConstraint("job_id", name=op.f("pk_jobs")),
    )
    op.create_index("ix_jobs_status_created_at", "jobs", ["status", "created_at"], unique=False)
    op.create_table(
        "finding",
        sa.Column("id", sa.Text(), nullable=False),
        sa.Column("project_id", sa.UUID(), nullable=False),
        sa.Column("agent", sa.Text(), nullable=False),
        sa.Column("agent_version", sa.Text(), nullable=False),
        sa.Column("snapshot_id", sa.Text(), nullable=False),
        sa.Column("agent_run_id", sa.UUID(), nullable=True),
        sa.Column("kind", sa.Text(), nullable=False),
        sa.Column("claim", sa.Text(), nullable=False),
        sa.Column("confidence", sa.Text(), nullable=False),
        sa.Column("gap", sa.Text(), nullable=True),
        sa.Column("missing_input", sa.Text(), nullable=True),
        sa.Column("status", sa.Text(), nullable=False),
        sa.Column("flags", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("payload", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint(
            "agent IN ('business_rules', 'database_discovery', 'integration', 'architecture', 'full_kt')",
            name=op.f("ck_finding_agent"),
        ),
        sa.CheckConstraint(
            "confidence <> 'Certain' OR kind = 'code_fact'",
            name=op.f("ck_finding_certain_is_code_fact"),
        ),
        sa.CheckConstraint(
            "confidence <> 'Guessing' OR (gap IS NOT NULL AND gap <> '')",
            name=op.f("ck_finding_guessing_has_gap"),
        ),
        sa.CheckConstraint(
            "confidence <> 'Unknown' OR (missing_input IS NOT NULL AND missing_input <> '')",
            name=op.f("ck_finding_unknown_has_missing_input"),
        ),
        sa.CheckConstraint(
            "confidence IN ('Certain', 'Likely', 'Guessing', 'Unknown')",
            name=op.f("ck_finding_confidence"),
        ),
        sa.CheckConstraint(
            "id ~ '^(BR-R|DB-T|IN-X|AR-C|KT-S)-[0-9]{4,}$'", name=op.f("ck_finding_id_format")
        ),
        sa.CheckConstraint(
            "kind IN ('code_fact', 'business_intent', 'inference')", name=op.f("ck_finding_kind")
        ),
        sa.CheckConstraint(
            "status IN ('Candidate', 'Under Review', 'Verified', 'Rejected', 'Needs Evidence')",
            name=op.f("ck_finding_status"),
        ),
        sa.ForeignKeyConstraint(
            ["agent_run_id"],
            ["agent_run.agent_run_id"],
            name=op.f("fk_finding_agent_run_id_agent_run"),
        ),
        sa.ForeignKeyConstraint(
            ["snapshot_id"],
            ["snapshot.snapshot_id"],
            name=op.f("fk_finding_snapshot_id_snapshot"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_finding")),
    )
    op.create_index(
        "ix_finding_snapshot_id_agent", "finding", ["snapshot_id", "agent"], unique=False
    )
    op.create_table(
        "masking_event",
        sa.Column("masking_event_id", sa.UUID(), nullable=False),
        sa.Column("project_id", sa.UUID(), nullable=False),
        sa.Column("snapshot_id", sa.Text(), nullable=False),
        sa.Column("agent_run_id", sa.UUID(), nullable=True),
        sa.Column("type", sa.Text(), nullable=False),
        sa.Column("count", sa.Integer(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint("count >= 0", name=op.f("ck_masking_event_count")),
        sa.ForeignKeyConstraint(
            ["agent_run_id"],
            ["agent_run.agent_run_id"],
            name=op.f("fk_masking_event_agent_run_id_agent_run"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["snapshot_id"],
            ["snapshot.snapshot_id"],
            name=op.f("fk_masking_event_snapshot_id_snapshot"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("masking_event_id", name=op.f("pk_masking_event")),
    )
    op.create_table(
        "model_call",
        sa.Column("model_call_id", sa.UUID(), nullable=False),
        sa.Column("project_id", sa.UUID(), nullable=False),
        sa.Column("agent_run_id", sa.UUID(), nullable=True),
        sa.Column("operation", sa.Text(), nullable=False),
        sa.Column("model", sa.Text(), nullable=False),
        sa.Column("prompt_version", sa.Text(), nullable=True),
        sa.Column("prompt_hash", sa.Text(), nullable=True),
        sa.Column("temperature", sa.Numeric(precision=4, scale=3), nullable=True),
        sa.Column("input_tokens", sa.Integer(), nullable=False),
        sa.Column("output_tokens", sa.Integer(), nullable=False),
        sa.Column("latency_ms", sa.Integer(), nullable=False),
        sa.Column("cost_inr", sa.Numeric(precision=14, scale=4), nullable=False),
        sa.Column("error_class", sa.Text(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint("operation IN ('chat', 'embed')", name=op.f("ck_model_call_operation")),
        sa.CheckConstraint("cost_inr >= 0", name=op.f("ck_model_call_cost")),
        sa.CheckConstraint(
            "input_tokens >= 0 AND output_tokens >= 0 AND latency_ms >= 0",
            name=op.f("ck_model_call_non_negative"),
        ),
        sa.ForeignKeyConstraint(
            ["agent_run_id"],
            ["agent_run.agent_run_id"],
            name=op.f("fk_model_call_agent_run_id_agent_run"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("model_call_id", name=op.f("pk_model_call")),
    )
    op.create_table(
        "tool_call_log",
        sa.Column("tool_call_id", sa.UUID(), nullable=False),
        sa.Column("project_id", sa.UUID(), nullable=False),
        sa.Column("agent_run_id", sa.UUID(), nullable=False),
        sa.Column("snapshot_id", sa.Text(), nullable=False),
        sa.Column("tool", sa.Text(), nullable=False),
        sa.Column("ranges", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("error_code", sa.Text(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(
            ["agent_run_id"],
            ["agent_run.agent_run_id"],
            name=op.f("fk_tool_call_log_agent_run_id_agent_run"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["snapshot_id"],
            ["snapshot.snapshot_id"],
            name=op.f("fk_tool_call_log_snapshot_id_snapshot"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("tool_call_id", name=op.f("pk_tool_call_log")),
    )
    op.create_table(
        "conflict",
        sa.Column("conflict_id", sa.UUID(), nullable=False),
        sa.Column("project_id", sa.UUID(), nullable=False),
        sa.Column("snapshot_id", sa.Text(), nullable=False),
        sa.Column("entity", sa.Text(), nullable=False),
        sa.Column("finding_a", sa.Text(), nullable=False),
        sa.Column("finding_b", sa.Text(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint("finding_a <> finding_b", name=op.f("ck_conflict_distinct_findings")),
        sa.ForeignKeyConstraint(
            ["finding_a"],
            ["finding.id"],
            name=op.f("fk_conflict_finding_a_finding"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["finding_b"],
            ["finding.id"],
            name=op.f("fk_conflict_finding_b_finding"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["snapshot_id"],
            ["snapshot.snapshot_id"],
            name=op.f("fk_conflict_snapshot_id_snapshot"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("conflict_id", name=op.f("pk_conflict")),
    )
    op.create_table(
        "evidence",
        sa.Column("evidence_id", sa.UUID(), nullable=False),
        sa.Column("finding_id", sa.Text(), nullable=False),
        sa.Column("project_id", sa.UUID(), nullable=False),
        sa.Column("ordinal", sa.Integer(), nullable=False),
        sa.Column("file", sa.Text(), nullable=False),
        sa.Column("start_line", sa.Integer(), nullable=False),
        sa.Column("end_line", sa.Integer(), nullable=False),
        sa.Column("content_hash", sa.Text(), nullable=False),
        sa.CheckConstraint(
            "content_hash ~ '^sha256:[0-9a-f]{64}$'", name=op.f("ck_evidence_hash_format")
        ),
        sa.CheckConstraint(
            "start_line >= 1 AND start_line <= end_line", name=op.f("ck_evidence_line_range")
        ),
        sa.ForeignKeyConstraint(
            ["finding_id"],
            ["finding.id"],
            name=op.f("fk_evidence_finding_id_finding"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("evidence_id", name=op.f("pk_evidence")),
        sa.UniqueConstraint("finding_id", "ordinal", name=op.f("uq_evidence_finding_id_ordinal")),
    )
    op.create_table(
        "review",
        sa.Column("review_id", sa.UUID(), nullable=False),
        sa.Column("finding_id", sa.Text(), nullable=False),
        sa.Column("project_id", sa.UUID(), nullable=False),
        sa.Column("reviewer", sa.Text(), nullable=False),
        sa.Column("decision", sa.Text(), nullable=False),
        sa.Column("reason", sa.Text(), nullable=True),
        sa.Column("correction", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint(
            "decision <> 'rejected' OR (reason IS NOT NULL AND reason <> '')",
            name=op.f("ck_review_rejected_has_reason"),
        ),
        sa.CheckConstraint(
            "decision IN ('under_review', 'verified', 'rejected', 'needs_evidence')",
            name=op.f("ck_review_decision"),
        ),
        sa.ForeignKeyConstraint(
            ["finding_id"],
            ["finding.id"],
            name=op.f("fk_review_finding_id_finding"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("review_id", name=op.f("pk_review")),
    )

    _create_guards()


def downgrade() -> None:
    _drop_guards()
    op.drop_table("review")
    op.drop_table("evidence")
    op.drop_table("conflict")
    op.drop_table("tool_call_log")
    op.drop_table("model_call")
    op.drop_table("masking_event")
    op.drop_index("ix_finding_snapshot_id_agent", table_name="finding")
    op.drop_table("finding")
    op.drop_index("ix_jobs_status_created_at", table_name="jobs")
    op.drop_table("jobs")
    op.drop_table("chunk")
    op.drop_table("agent_run")
    op.drop_table("run")
    op.drop_table("file")
    op.drop_table("snapshot")
    op.drop_table("audit_log")
    op.execute("DROP EXTENSION IF EXISTS vector")


APPEND_ONLY = (
    "evidence",
    "review",
    "model_call",
    "tool_call_log",
    "audit_log",
    "masking_event",
)

# Database-level invariants (AGENTS.md section 8). DDL only; no application data is touched.
# pg_trigger_depth() > 1 means the DELETE comes from an FK cascade (snapshot deletion, BR-SEC-05);
# a direct DELETE runs at depth 1 and is refused.
GUARD_FUNCTIONS = """
CREATE FUNCTION forbid_update_delete() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
  IF TG_OP = 'DELETE' AND pg_trigger_depth() > 1 THEN
    RETURN OLD;
  END IF;
  RAISE EXCEPTION '% is append-only: % refused', TG_TABLE_NAME, TG_OP
    USING ERRCODE = 'integrity_constraint_violation';
END $$;

CREATE FUNCTION finding_guard() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
  IF TG_OP = 'INSERT' THEN
    -- BR-P-04: a new finding is always a Candidate, whatever the caller sends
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
  -- UPDATE: overlay, not overwrite. Only status and flags may change (BR-HR-04).
  IF (to_jsonb(NEW) - 'status' - 'flags') IS DISTINCT FROM (to_jsonb(OLD) - 'status' - 'flags') THEN
    RAISE EXCEPTION 'finding claim, confidence and evidence are immutable'
      USING ERRCODE = 'integrity_constraint_violation';
  END IF;
  -- BR-P-04, BR-HR-02: Verified needs a verifying review row
  IF NEW.status = 'Verified' AND OLD.status <> 'Verified' AND NOT EXISTS (
    SELECT 1 FROM review WHERE finding_id = NEW.id AND decision = 'verified'
  ) THEN
    RAISE EXCEPTION 'Verified requires a review row with decision verified'
      USING ERRCODE = 'integrity_constraint_violation';
  END IF;
  RETURN NEW;
END $$;
"""


def _create_guards() -> None:
    for statement in GUARD_FUNCTIONS.split("\nCREATE FUNCTION ")[1:]:
        op.execute("CREATE FUNCTION " + statement)
    for table in APPEND_ONLY:
        op.execute(
            f"CREATE TRIGGER {table}_append_only BEFORE UPDATE OR DELETE ON {table} "
            "FOR EACH ROW EXECUTE FUNCTION forbid_update_delete()"
        )
    op.execute(
        "CREATE TRIGGER finding_guard BEFORE INSERT OR UPDATE OR DELETE ON finding "
        "FOR EACH ROW EXECUTE FUNCTION finding_guard()"
    )


def _drop_guards() -> None:
    op.execute("DROP TRIGGER finding_guard ON finding")
    for table in APPEND_ONLY:
        op.execute(f"DROP TRIGGER {table}_append_only ON {table}")
    op.execute("DROP FUNCTION finding_guard()")
    op.execute("DROP FUNCTION forbid_update_delete()")
