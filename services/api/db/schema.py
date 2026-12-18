"""Table definitions (SQLAlchemy Core). Matches docs/data-contract.md. The migration is kept in
sync by hand and tests/db/test_migration.py fails on any drift.

Every table carries project_id (spec section 5, v1 scope). Enum sets come from the Pydantic
models, so the contract has one definition.
"""

from typing import Any, get_args

import sqlalchemy as sa
from pgvector.sqlalchemy import Vector
from sqlalchemy.dialects.postgresql import JSONB, TSVECTOR, UUID

from services.api.models.findings import Agent, Confidence, Kind, ReviewDecision, Status
from services.api.models.runs import AgentRunStatus
from services.api.models.snapshot import ChunkKind, Encoding, ExcludedReason, SourceKind

# 768 fits pgvector's 2000-dimension limit for HNSW/IVFFlat indexes. Open question OQ-4.
EMBEDDING_DIM = 768
CHUNK_TSV_EXPRESSION = (
    "to_tsvector('simple', translate(regexp_replace(coalesce(symbol, '') || ' ' || text, "
    r"'([a-z0-9])([A-Z])', '\1 \2', 'g'), '._', '  '))"
)

metadata = sa.MetaData(
    naming_convention={
        "ix": "ix_%(table_name)s_%(column_0_N_name)s",
        "uq": "uq_%(table_name)s_%(column_0_N_name)s",
        "ck": "ck_%(table_name)s_%(constraint_name)s",
        "fk": "fk_%(table_name)s_%(column_0_N_name)s_%(referred_table_name)s",
        "pk": "pk_%(table_name)s",
    }
)

RUN_STATUS = ("queued", "running", "completed", "failed", "incomplete", "stopped_budget")
JOB_STATUS = ("queued", "running", "done", "failed")


def _in(column: str, values: tuple[Any, ...]) -> str:
    return f"{column} IN ({', '.join(repr(v) for v in values)})"


def _enum_check(name: str, column: str, values: tuple[Any, ...]) -> sa.CheckConstraint:
    return sa.CheckConstraint(_in(column, values), name=name)


def _project() -> sa.Column[Any]:
    return sa.Column("project_id", UUID(as_uuid=True), nullable=False)


def _ts(name: str, nullable: bool = False) -> sa.Column[Any]:
    return sa.Column(name, sa.DateTime(timezone=True), nullable=nullable)


def _fk_snapshot(ondelete: str = "CASCADE") -> sa.Column[Any]:
    return sa.Column(
        "snapshot_id",
        sa.Text,
        sa.ForeignKey("snapshot.snapshot_id", ondelete=ondelete),
        nullable=False,
    )


snapshot = sa.Table(
    "snapshot",
    metadata,
    sa.Column("snapshot_id", sa.Text, primary_key=True),
    _project(),
    sa.Column("source_kind", sa.Text, nullable=False),
    sa.Column("source_ref", sa.Text, nullable=False),
    sa.Column("checksum", sa.Text, nullable=False),
    _ts("created_at"),
    sa.Column("file_count", sa.Integer, nullable=False),
    sa.Column("line_count", sa.Integer, nullable=False),
    sa.Column("read_only_path", sa.Text, nullable=False),
    sa.CheckConstraint(r"snapshot_id ~ '^snap_[0-9a-f]{16}$'", name="id_format"),
    _enum_check("source_kind", "source_kind", get_args(SourceKind)),
    sa.CheckConstraint("file_count >= 0 AND line_count >= 0", name="counts"),
    # Unique snapshot checksum per project (AGENTS.md section 8)
    sa.UniqueConstraint("project_id", "checksum"),
)

file = sa.Table(
    "file",
    metadata,
    _fk_snapshot(),
    sa.Column("path", sa.Text, nullable=False),
    _project(),
    sa.Column("language", sa.Text),
    sa.Column("line_count", sa.Integer, nullable=False),
    sa.Column("content_hash", sa.Text, nullable=False),
    sa.Column("excluded_reason", sa.Text),  # BR-IN-03
    sa.Column("encoding", sa.Text),  # OQ-7
    sa.PrimaryKeyConstraint("snapshot_id", "path"),
    sa.CheckConstraint(r"content_hash ~ '^sha256:[0-9a-f]{64}$'", name="hash_format"),
    sa.CheckConstraint(
        "excluded_reason IS NULL OR " + _in("excluded_reason", get_args(ExcludedReason)),
        name="excluded_reason",
    ),
    sa.CheckConstraint(
        "encoding IS NULL OR " + _in("encoding", get_args(Encoding)), name="encoding"
    ),
    sa.CheckConstraint("line_count >= 0", name="line_count"),
)

chunk = sa.Table(
    "chunk",
    metadata,
    sa.Column("chunk_id", UUID(as_uuid=True), primary_key=True),
    _fk_snapshot(),
    sa.Column("file_path", sa.Text, nullable=False),
    _project(),
    sa.Column("kind", sa.Text, nullable=False),
    sa.Column("symbol", sa.Text),
    sa.Column("start_line", sa.Integer, nullable=False),
    sa.Column("end_line", sa.Integer, nullable=False),
    sa.Column("content_hash", sa.Text, nullable=False),
    sa.Column("text", sa.Text, nullable=False),  # masked before storage (BR-SEC-01)
    sa.Column("embedding", Vector(EMBEDDING_DIM)),
    # Keyword search (spec section 12): 'simple' config, because code is not English prose.
    # Camel case, '.' and '_' are split into words first; otherwise Postgres keeps
    # "OrderService.cancel" as one token and a search for "cancel" finds nothing.
    sa.Column("tsv", TSVECTOR, sa.Computed(CHUNK_TSV_EXPRESSION, persisted=True)),
    sa.ForeignKeyConstraint(
        ["snapshot_id", "file_path"], ["file.snapshot_id", "file.path"], ondelete="CASCADE"
    ),
    _enum_check("kind", "kind", get_args(ChunkKind)),
    sa.CheckConstraint("start_line >= 1 AND start_line <= end_line", name="line_range"),
    sa.CheckConstraint(r"content_hash ~ '^sha256:[0-9a-f]{64}$'", name="hash_format"),
    sa.Index("ix_chunk_snapshot_id", "snapshot_id"),
    sa.Index("ix_chunk_tsv", "tsv", postgresql_using="gin"),
    sa.Index(
        "ix_chunk_embedding",
        "embedding",
        postgresql_using="hnsw",
        postgresql_ops={"embedding": "vector_cosine_ops"},
    ),
)

run = sa.Table(
    "run",
    metadata,
    sa.Column("run_id", UUID(as_uuid=True), primary_key=True),
    _project(),
    _fk_snapshot(),
    sa.Column("status", sa.Text, nullable=False),
    sa.Column("budget", JSONB, nullable=False),
    sa.Column("report", JSONB),  # RunReport, set when the run ends
    sa.Column("rules_version", sa.Text, nullable=False),  # BR-CC-03
    _ts("created_at"),
    _ts("started_at", nullable=True),
    _ts("ended_at", nullable=True),
    _enum_check("status", "status", RUN_STATUS),
)

agent_run = sa.Table(
    "agent_run",
    metadata,
    sa.Column("agent_run_id", UUID(as_uuid=True), primary_key=True),
    sa.Column(
        "run_id",
        UUID(as_uuid=True),
        sa.ForeignKey("run.run_id", ondelete="CASCADE"),
        nullable=False,
    ),
    _project(),
    sa.Column("agent", sa.Text, nullable=False),
    sa.Column("agent_version", sa.Text, nullable=False),
    sa.Column("prompt_hash", sa.Text, nullable=False),
    sa.Column("model", sa.Text, nullable=False),
    sa.Column("status", sa.Text, nullable=False),
    sa.Column("coverage_pct", sa.Numeric(5, 2)),
    sa.Column("cost_inr", sa.Numeric(14, 4), nullable=False),  # money is never a float
    sa.Column("error_class", sa.Text),  # provider errors fail the run, never make findings
    _ts("started_at", nullable=True),
    _ts("ended_at", nullable=True),
    _enum_check("agent", "agent", get_args(Agent)),
    _enum_check("status", "status", get_args(AgentRunStatus)),
    sa.CheckConstraint("coverage_pct IS NULL OR coverage_pct BETWEEN 0 AND 100", name="coverage"),
    sa.CheckConstraint("cost_inr >= 0", name="cost"),
)

finding = sa.Table(
    "finding",
    metadata,
    sa.Column("id", sa.Text, nullable=False),
    _project(),
    sa.Column("agent", sa.Text, nullable=False),
    sa.Column("agent_version", sa.Text, nullable=False),
    _fk_snapshot(),
    sa.Column(
        "agent_run_id",
        UUID(as_uuid=True),
        sa.ForeignKey("agent_run.agent_run_id"),
    ),
    sa.Column("kind", sa.Text, nullable=False),
    sa.Column("claim", sa.Text, nullable=False),
    sa.Column("confidence", sa.Text, nullable=False),
    sa.Column("gap", sa.Text),
    sa.Column("missing_input", sa.Text),
    sa.Column("status", sa.Text, nullable=False),
    sa.Column("flags", JSONB, nullable=False),
    sa.Column("payload", JSONB, nullable=False),
    _ts("created_at"),
    # OQ-6: a finding ID is unique within a snapshot, so a re-check on a new snapshot can keep it
    sa.PrimaryKeyConstraint("id", "snapshot_id"),
    sa.CheckConstraint(r"id ~ '^(BR-R|DB-T|IN-X|AR-C|KT-S)-[0-9]{4,}$'", name="id_format"),
    _enum_check("agent", "agent", get_args(Agent)),
    _enum_check("kind", "kind", get_args(Kind)),
    _enum_check("confidence", "confidence", get_args(Confidence)),
    _enum_check("status", "status", get_args(Status)),
    # BR-CF-03, BR-P-03: Certain is only for code facts
    sa.CheckConstraint(
        "confidence <> 'Certain' OR kind = 'code_fact'", name="certain_is_code_fact"
    ),
    sa.CheckConstraint(
        "confidence <> 'Guessing' OR (gap IS NOT NULL AND gap <> '')", name="guessing_has_gap"
    ),
    sa.CheckConstraint(
        "confidence <> 'Unknown' OR (missing_input IS NOT NULL AND missing_input <> '')",
        name="unknown_has_missing_input",  # BR-P-02
    ),
    sa.Index("ix_finding_snapshot_id_agent", "snapshot_id", "agent"),
)

evidence = sa.Table(
    "evidence",
    metadata,
    sa.Column("evidence_id", UUID(as_uuid=True), primary_key=True),
    sa.Column("finding_id", sa.Text, nullable=False),
    sa.Column("snapshot_id", sa.Text, nullable=False),
    _project(),
    sa.Column("ordinal", sa.Integer, nullable=False),
    sa.Column("file", sa.Text, nullable=False),
    sa.Column("start_line", sa.Integer, nullable=False),
    sa.Column("end_line", sa.Integer, nullable=False),
    sa.Column("content_hash", sa.Text, nullable=False),
    sa.ForeignKeyConstraint(
        ["finding_id", "snapshot_id"], ["finding.id", "finding.snapshot_id"], ondelete="CASCADE"
    ),
    sa.UniqueConstraint("finding_id", "snapshot_id", "ordinal"),
    sa.CheckConstraint("start_line >= 1 AND start_line <= end_line", name="line_range"),
    sa.CheckConstraint(r"content_hash ~ '^sha256:[0-9a-f]{64}$'", name="hash_format"),
)

review = sa.Table(
    "review",
    metadata,
    sa.Column("review_id", UUID(as_uuid=True), primary_key=True),
    sa.Column("finding_id", sa.Text, nullable=False),
    sa.Column("snapshot_id", sa.Text, nullable=False),
    _project(),
    sa.Column("reviewer", sa.Text, nullable=False),
    sa.Column("decision", sa.Text, nullable=False),
    sa.Column("reason", sa.Text),
    sa.Column("correction", JSONB),  # overlay; the finding is never edited (BR-HR-04)
    _ts("created_at"),
    sa.ForeignKeyConstraint(
        ["finding_id", "snapshot_id"], ["finding.id", "finding.snapshot_id"], ondelete="CASCADE"
    ),
    _enum_check("decision", "decision", get_args(ReviewDecision)),
    sa.CheckConstraint(
        "decision <> 'rejected' OR (reason IS NOT NULL AND reason <> '')",
        name="rejected_has_reason",  # BR-HR-03
    ),
)

model_call = sa.Table(
    "model_call",
    metadata,
    sa.Column("model_call_id", UUID(as_uuid=True), primary_key=True),
    _project(),
    sa.Column(
        "agent_run_id",
        UUID(as_uuid=True),
        sa.ForeignKey("agent_run.agent_run_id", ondelete="CASCADE"),
    ),
    sa.Column("operation", sa.Text, nullable=False),
    sa.Column("model", sa.Text, nullable=False),  # BR-OR-04
    sa.Column("prompt_version", sa.Text),
    sa.Column("prompt_hash", sa.Text),
    sa.Column("temperature", sa.Numeric(4, 3)),
    sa.Column("input_tokens", sa.Integer, nullable=False),
    sa.Column("output_tokens", sa.Integer, nullable=False),
    sa.Column("latency_ms", sa.Integer, nullable=False),
    sa.Column("cost_inr", sa.Numeric(14, 4), nullable=False),
    sa.Column("error_class", sa.Text),
    _ts("created_at"),
    _enum_check("operation", "operation", ("chat", "embed")),
    sa.CheckConstraint(
        "input_tokens >= 0 AND output_tokens >= 0 AND latency_ms >= 0", name="non_negative"
    ),
    sa.CheckConstraint("cost_inr >= 0", name="cost"),
)

tool_call_log = sa.Table(
    "tool_call_log",
    metadata,
    sa.Column("tool_call_id", UUID(as_uuid=True), primary_key=True),
    _project(),
    sa.Column(
        "agent_run_id",
        UUID(as_uuid=True),
        sa.ForeignKey("agent_run.agent_run_id", ondelete="CASCADE"),
        nullable=False,
    ),
    _fk_snapshot(),
    sa.Column("tool", sa.Text, nullable=False),
    sa.Column(
        "ranges", JSONB, nullable=False
    ),  # [{file, start_line, end_line}] returned; feeds coverage
    sa.Column("error_code", sa.Text),
    _ts("created_at"),
)

masking_event = sa.Table(
    "masking_event",
    metadata,
    sa.Column("masking_event_id", UUID(as_uuid=True), primary_key=True),
    _project(),
    _fk_snapshot(),
    sa.Column(
        "agent_run_id",
        UUID(as_uuid=True),
        sa.ForeignKey("agent_run.agent_run_id", ondelete="CASCADE"),
    ),
    sa.Column("type", sa.Text, nullable=False),
    sa.Column(
        "count", sa.Integer, nullable=False
    ),  # type and count only, never the value (BR-SEC-01)
    _ts("created_at"),
    sa.CheckConstraint("count >= 0", name="count"),
)

conflict = sa.Table(
    "conflict",
    metadata,
    sa.Column("conflict_id", UUID(as_uuid=True), primary_key=True),
    _project(),
    _fk_snapshot(),
    sa.Column("entity", sa.Text, nullable=False),  # normalised entity name (BR-OUT-05)
    sa.Column("finding_a", sa.Text, nullable=False),
    sa.Column("finding_b", sa.Text, nullable=False),
    _ts("created_at"),
    # both findings belong to the conflict's snapshot
    sa.ForeignKeyConstraint(
        ["finding_a", "snapshot_id"], ["finding.id", "finding.snapshot_id"], ondelete="CASCADE"
    ),
    sa.ForeignKeyConstraint(
        ["finding_b", "snapshot_id"], ["finding.id", "finding.snapshot_id"], ondelete="CASCADE"
    ),
    sa.CheckConstraint("finding_a <> finding_b", name="distinct_findings"),
)

audit_log = sa.Table(
    "audit_log",
    metadata,
    sa.Column("audit_id", sa.BigInteger, sa.Identity(), primary_key=True),
    _project(),
    _ts("at"),
    sa.Column("actor", sa.Text, nullable=False),
    sa.Column("action", sa.Text, nullable=False),
    # Not a foreign key on purpose: the entry recording a snapshot deletion outlives it (BR-SEC-05).
    sa.Column("snapshot_id", sa.Text),
    sa.Column("detail", JSONB, nullable=False),
)

jobs = sa.Table(
    "jobs",
    metadata,
    sa.Column("job_id", UUID(as_uuid=True), primary_key=True),
    _project(),
    sa.Column("run_id", UUID(as_uuid=True), sa.ForeignKey("run.run_id", ondelete="CASCADE")),
    sa.Column("kind", sa.Text, nullable=False),
    sa.Column("status", sa.Text, nullable=False),
    sa.Column("payload", JSONB, nullable=False),
    sa.Column("attempts", sa.Integer, nullable=False),
    sa.Column("locked_at", sa.DateTime(timezone=True)),
    sa.Column("locked_by", sa.Text),
    sa.Column("error", sa.Text),
    _ts("created_at"),
    _ts("updated_at"),
    _enum_check("status", "status", JOB_STATUS),
    sa.CheckConstraint("attempts >= 0", name="attempts"),
    # claimed with SELECT ... FOR UPDATE SKIP LOCKED (spec section 10)
    sa.Index("ix_jobs_status_created_at", "status", "created_at"),
)

# Tables that never allow UPDATE (AGENTS.md section 8). finding has its own narrower rule.
APPEND_ONLY = ("evidence", "review", "model_call", "tool_call_log", "audit_log", "masking_event")
