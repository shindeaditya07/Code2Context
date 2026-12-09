"""Shared types for the data contract (docs/data-contract.md, Conventions)."""

from datetime import UTC, datetime
from typing import Annotated

from pydantic import AfterValidator, BaseModel, ConfigDict, PlainSerializer, StringConstraints


class ContractModel(BaseModel):
    """Base for every boundary model: unknown fields are rejected."""

    model_config = ConfigDict(extra="forbid", frozen=True)


def _require_utc(value: datetime) -> datetime:
    # Contract: timestamps are timezone-aware UTC, never naive.
    if value.tzinfo is None or value.utcoffset() != UTC.utcoffset(None):
        raise ValueError("timestamp must be timezone-aware UTC")
    return value


def _to_z(value: datetime) -> str:
    return value.astimezone(UTC).isoformat().replace("+00:00", "Z")


UtcDatetime = Annotated[datetime, AfterValidator(_require_utc), PlainSerializer(_to_z)]
ContentHash = Annotated[str, StringConstraints(pattern=r"^sha256:[0-9a-f]{64}$")]
SnapshotId = Annotated[str, StringConstraints(pattern=r"^snap_[0-9a-f]{16}$")]
NonEmptyStr = Annotated[str, StringConstraints(min_length=1)]
