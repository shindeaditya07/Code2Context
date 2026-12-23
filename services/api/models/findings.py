"""Evidence, Finding, agent payloads and Review (docs/data-contract.md)."""

from itertools import combinations
from typing import Literal
from uuid import UUID

from pydantic import Field, StrictBool, model_validator

from .base import ContentHash, ContractModel, NonEmptyStr, SnapshotId, UtcDatetime

Agent = Literal["business_rules", "database_discovery", "integration", "architecture", "full_kt"]
Confidence = Literal["Certain", "Likely", "Guessing", "Unknown"]
Kind = Literal["code_fact", "business_intent", "inference"]
Status = Literal["Candidate", "Under Review", "Verified", "Rejected", "Needs Evidence"]
ReviewDecision = Literal["under_review", "verified", "rejected", "needs_evidence"]
Flag = Literal["evidence_changed", "evidence_missing", "conflict", "confidence_downgraded"]


class Evidence(ContractModel):
    file: NonEmptyStr
    start_line: int = Field(ge=1)
    end_line: int = Field(ge=1)
    content_hash: ContentHash

    @model_validator(mode="after")
    def _ordered_lines(self) -> "Evidence":
        if self.start_line > self.end_line:
            raise ValueError("start_line must be <= end_line")
        return self


def independent(a: Evidence, b: Evidence) -> bool:
    """A2: different files, or non-overlapping line ranges in one file."""
    if a.file != b.file:
        return True
    return a.end_line < b.start_line or b.end_line < a.start_line


class BusinessRulePayload(ContractModel):
    condition: NonEmptyStr  # BR section 7.16: all three required
    action: NonEmptyStr
    outcome: NonEmptyStr
    rule_kind: Literal["validation", "calculation", "state_transition", "configuration"]


class DbTablePayload(ContractModel):
    object: Literal["table"]
    name: NonEmptyStr
    columns: list[str]
    primary_key: list[str]
    declared_foreign_keys: list[str]


class DbRelationshipPayload(ContractModel):
    object: Literal["relationship"]
    from_table: NonEmptyStr
    from_columns: list[str]
    to_table: NonEmptyStr
    to_columns: list[str]
    declared: StrictBool  # mandatory (BR section 7.7); 1 or "true" are not booleans (fail closed)
    basis: NonEmptyStr


class IntegrationPayload(ContractModel):
    system: NonEmptyStr
    direction: Literal["inbound", "outbound", "both"]
    protocol: NonEmptyStr
    data_exchanged: NonEmptyStr
    config_location: NonEmptyStr
    state: Literal["active", "disabled", "commented_out", "unknown"]


class ArchitecturePayload(ContractModel):
    component: NonEmptyStr
    layer: NonEmptyStr
    depends_on: list[str]
    origin: Literal["detected", "assumed"]
    pattern: str | None
    pattern_basis: str | None

    @model_validator(mode="after")
    def _pattern_needs_basis(self) -> "ArchitecturePayload":
        # BR section 7.2: a named pattern must say why
        if self.pattern and not self.pattern_basis:
            raise ValueError("pattern_basis is required when pattern is set")
        return self


class FullKtPayload(ContractModel):
    section: Literal["purpose", "modules", "flows", "risks", "open_questions"]
    references: list[str]


def validate_payload(agent: Agent, payload: dict[str, object]) -> None:
    """Validate an agent payload against its model; raises ValidationError."""
    if agent == "business_rules":
        BusinessRulePayload.model_validate(payload)
    elif agent == "database_discovery":
        kind = payload.get("object")
        model = DbRelationshipPayload if kind == "relationship" else DbTablePayload
        model.model_validate(payload)
    elif agent == "integration":
        IntegrationPayload.model_validate(payload)
    elif agent == "architecture":
        ArchitecturePayload.model_validate(payload)
    else:
        FullKtPayload.model_validate(payload)


class Finding(ContractModel):
    id: str = Field(pattern=r"^(BR-R|DB-T|IN-X|AR-C|KT-S)-\d{4,}$")
    agent: Agent
    agent_version: str = Field(pattern=r"^\d+\.\d+\.\d+$")
    snapshot_id: SnapshotId
    kind: Kind
    claim: NonEmptyStr
    confidence: Confidence
    gap: str | None
    missing_input: str | None
    evidence: list[Evidence]
    status: Status
    flags: list[Flag]
    payload: dict[str, object]

    @model_validator(mode="after")
    def _allowed_combination(self) -> "Finding":
        """Allowed combinations table. Fails closed: any violation is a validation error."""
        c, ev = self.confidence, self.evidence
        if c == "Certain":
            # BR-CF-03, BR-P-03: Certain is only for facts a reader can open and check
            if self.kind != "code_fact":
                raise ValueError("Certain requires kind=code_fact")
            if len(ev) < 1:
                raise ValueError("Certain requires at least 1 evidence")
        elif c == "Likely":
            if not any(independent(a, b) for a, b in combinations(ev, 2)):
                raise ValueError("Likely requires at least 2 independent evidence items")
        elif c == "Guessing":
            if len(ev) < 1 or not self.gap:
                raise ValueError("Guessing requires evidence and a non-empty gap")
        elif not self.missing_input:  # Unknown, BR-P-02
            raise ValueError("Unknown requires a non-empty missing_input")
        validate_payload(self.agent, self.payload)
        return self


class Review(ContractModel):
    review_id: UUID
    finding_id: NonEmptyStr
    reviewer: NonEmptyStr
    decision: ReviewDecision
    reason: str | None
    correction: dict[str, object] | None
    created_at: UtcDatetime

    @model_validator(mode="after")
    def _reject_needs_reason(self) -> "Review":
        # BR-HR-03
        if self.decision == "rejected" and not self.reason:
            raise ValueError("a rejection requires a reason")
        return self
