"""Snapshot, File and Chunk (docs/data-contract.md)."""

from typing import Literal
from uuid import UUID

from pydantic import Field, model_validator

from .base import ContentHash, ContractModel, NonEmptyStr, SnapshotId, UtcDatetime

SourceKind = Literal["local_path", "archive", "git_ref"]
ChunkKind = Literal["class", "method", "function", "sql_object", "window"]
ExcludedReason = Literal["binary", "generated", "minified", "vendored", "data_file", "too_large"]
# OQ-7: how a file's bytes were decoded. Stored so a later decoder change cannot alter snapshots.
Encoding = Literal["utf-8", "cp1252", "latin-1"]


class Snapshot(ContractModel):
    snapshot_id: SnapshotId
    project_id: UUID
    source_kind: SourceKind
    source_ref: NonEmptyStr  # BR-IN-01
    checksum: NonEmptyStr
    created_at: UtcDatetime
    file_count: int = Field(ge=0)
    line_count: int = Field(ge=0)
    read_only_path: NonEmptyStr


class File(ContractModel):
    snapshot_id: SnapshotId
    path: NonEmptyStr
    language: str | None
    line_count: int = Field(ge=0)
    content_hash: ContentHash
    excluded_reason: ExcludedReason | None  # BR-IN-03
    encoding: Encoding | None  # null when no text was decoded (excluded without text)

    @model_validator(mode="after")
    def _posix_relative_path(self) -> "File":
        if "\\" in self.path or self.path.startswith("/") or ".." in self.path.split("/"):
            raise ValueError("path must be POSIX and relative to the snapshot root")
        return self


class Chunk(ContractModel):
    chunk_id: UUID
    snapshot_id: SnapshotId
    file_path: NonEmptyStr
    kind: ChunkKind
    symbol: str | None
    start_line: int = Field(ge=1)
    end_line: int = Field(ge=1)
    content_hash: ContentHash
    text: str  # masked before it gets here (BR-SEC-01)
    embedding: list[float]

    @model_validator(mode="after")
    def _ordered_lines(self) -> "Chunk":
        if self.start_line > self.end_line:
            raise ValueError("start_line must be <= end_line")
        return self
