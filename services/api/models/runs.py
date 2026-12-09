"""AgentRun, RunReport and ArtifactHeader (docs/data-contract.md)."""

from typing import Literal
from uuid import UUID

from pydantic import Field

from .base import ContractModel, NonEmptyStr, SnapshotId, UtcDatetime
from .findings import Agent, Confidence

AgentRunStatus = Literal[
    "pending", "running", "completed", "failed", "incomplete", "stopped_budget"
]


class AgentRun(ContractModel):
    agent_run_id: UUID
    run_id: UUID
    agent: Agent
    agent_version: str = Field(pattern=r"^\d+\.\d+\.\d+$")
    prompt_hash: NonEmptyStr
    model: NonEmptyStr
    status: AgentRunStatus
    coverage_pct: float | None = Field(ge=0, le=100)
    cost_inr: float = Field(ge=0)
    started_at: UtcDatetime | None
    ended_at: UtcDatetime | None


class ExcludedInput(ContractModel):
    path: NonEmptyStr
    reason: NonEmptyStr


class MaskingEvent(ContractModel):
    """Type and count only, never the value (BR-SEC-01)."""

    type: NonEmptyStr
    count: int = Field(ge=0)


class RunReport(ContractModel):
    run_id: NonEmptyStr
    snapshot_id: SnapshotId
    agents_executed: list[str]
    agents_failed: list[str]
    agents_incomplete: list[str]
    excluded_inputs: list[ExcludedInput]
    coverage: dict[str, object]
    model_calls: int = Field(ge=0)
    cost_inr: float = Field(ge=0)
    budget: dict[str, object]
    masking_events: list[MaskingEvent]
    rules_version: NonEmptyStr


class ArtifactHeader(ContractModel):
    snapshot_id: SnapshotId
    agent: Agent
    agent_version: str = Field(pattern=r"^\d+\.\d+\.\d+$")
    generated_at: UtcDatetime
    confidence_summary: dict[Confidence, int]
    coverage_statement: NonEmptyStr
    rules_version: NonEmptyStr
    ai_produced_notice: NonEmptyStr
    headline_warning: str | None
