from datetime import UTC, datetime, timedelta, timezone
from typing import Any
from uuid import uuid4

import pytest
from pydantic import ValidationError

from services.api.models import File, Review, Snapshot

H = "sha256:" + "b" * 64


def snapshot(**over: Any) -> dict[str, Any]:
    base: dict[str, Any] = {
        "snapshot_id": "snap_0123456789abcdef",
        "project_id": str(uuid4()),
        "source_kind": "git_ref",
        "source_ref": "abc123",
        "checksum": "deadbeef",
        "created_at": datetime(2026, 12, 9, tzinfo=UTC),
        "file_count": 1,
        "line_count": 10,
        "read_only_path": "/data/snapshots/x",
    }
    base.update(over)
    return base


def test_snapshot_serialises_utc_with_z() -> None:
    dumped = Snapshot.model_validate(snapshot()).model_dump(mode="json")
    assert dumped["created_at"] == "2026-12-09T00:00:00Z"


@pytest.mark.parametrize(
    "ts", [datetime(2026, 12, 9), datetime(2026, 12, 9, tzinfo=timezone(timedelta(hours=5.5)))]
)
def test_naive_or_non_utc_timestamp_rejected(ts: datetime) -> None:
    with pytest.raises(ValidationError):
        Snapshot.model_validate(snapshot(created_at=ts))


@pytest.mark.parametrize("path", ["/etc/passwd", "a\\b.java", "../x.java", "a/../b.java"])
def test_file_path_must_be_relative_posix(path: str) -> None:
    with pytest.raises(ValidationError):
        File.model_validate(
            {
                "snapshot_id": "snap_0123456789abcdef",
                "path": path,
                "language": "java",
                "line_count": 1,
                "content_hash": H,
                "excluded_reason": None,
                "encoding": "utf-8",
            }
        )


def review(**over: Any) -> dict[str, Any]:
    base: dict[str, Any] = {
        "review_id": str(uuid4()),
        "finding_id": "BR-R-0001",
        "reviewer": "owner@example.com",
        "decision": "rejected",
        "reason": "wrong threshold",
        "correction": None,
        "created_at": datetime(2026, 12, 9, tzinfo=UTC),
    }
    base.update(over)
    return base


@pytest.mark.rule("BR-HR-03")
def test_rejection_requires_reason() -> None:
    Review.model_validate(review())
    with pytest.raises(ValidationError):
        Review.model_validate(review(reason=None))
    Review.model_validate(review(decision="verified", reason=None))
