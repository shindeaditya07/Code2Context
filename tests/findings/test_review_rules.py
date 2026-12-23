"""The pure parts of the review service (BR-HR-01 to BR-HR-04). The database parts: tests/db."""

from datetime import UTC, datetime
from typing import Any
from uuid import uuid4

import pytest

from services.api.findings import review as rv
from services.api.findings.errors import (
    CheckUnavailable,
    InvalidReview,
    InvalidTransition,
    NotAReviewer,
)
from services.api.findings.validators import SnapshotAccess
from services.api.indexing.ddl import extract_schema
from services.api.models.findings import Review

STATUSES = ["Candidate", "Under Review", "Verified", "Rejected", "Needs Evidence"]
DECISIONS = ["under_review", "verified", "rejected", "needs_evidence"]
ALLOWED = {
    ("Candidate", "under_review"),
    ("Under Review", "verified"),
    ("Under Review", "rejected"),
    ("Under Review", "needs_evidence"),
    ("Verified", "under_review"),  # reopen (OQ-14)
    ("Rejected", "under_review"),
    ("Needs Evidence", "under_review"),
}
RULE = {"condition": "c", "action": "a", "outcome": "o", "rule_kind": "validation"}
DDL = (
    "CREATE TABLE a (id INT PRIMARY KEY);\n"
    "CREATE TABLE b (id INT PRIMARY KEY, a_id INT REFERENCES a (id));\n"
)


def stored(**fields: Any) -> dict[str, Any]:
    base: dict[str, Any] = {
        "id": "BR-R-0001",
        "agent": "business_rules",
        "agent_version": "0.1.0",
        "kind": "code_fact",
        "claim": "Original claim.",
        "confidence": "Certain",
        "gap": None,
        "missing_input": None,
        "evidence": [
            {"file": "A.java", "start_line": 1, "end_line": 2, "content_hash": "sha256:" + "a" * 64}
        ],
        "status": "Under Review",
        "flags": [],
        "payload": RULE,
    }
    return {**base, **fields}


def relationship(declared: bool) -> dict[str, Any]:
    return {
        "object": "relationship",
        "from_table": "b",
        "from_columns": ["a_id"],
        "to_table": "a",
        "to_columns": ["id"],
        "declared": declared,
        "basis": "x",
    }


@pytest.mark.rule("BR-HR-02")
def test_only_the_reviewer_role_may_review() -> None:
    rv.require_reviewer(rv.Actor("o@example.com", frozenset({"owner", "reviewer"})))
    for roles in (frozenset(), frozenset({"owner"}), frozenset({"Reviewer"})):
        with pytest.raises(NotAReviewer):
            rv.require_reviewer(rv.Actor("o@example.com", roles))


@pytest.mark.rule("BR-HR-01")
@pytest.mark.parametrize("status", STATUSES)
@pytest.mark.parametrize("decision", DECISIONS)
def test_every_transition_is_allowed_or_refused_exactly_as_the_table_says(
    status: str, decision: str
) -> None:
    if (status, decision) in ALLOWED:
        rv.check_transition(status, decision)
    else:
        with pytest.raises(InvalidTransition) as raised:
            rv.check_transition(status, decision)
        assert (raised.value.status, raised.value.decision) == (status, decision)


@pytest.mark.rule("BR-HR-01")
def test_an_unknown_status_allows_nothing() -> None:
    with pytest.raises(InvalidTransition):
        rv.check_transition("Archived", "verified")


@pytest.mark.rule("BR-HR-03")
@pytest.mark.parametrize("reason", [None, ""])
def test_a_rejection_needs_a_reason_in_the_review_model(reason: str | None) -> None:
    kwargs: dict[str, Any] = {
        "review_id": uuid4(),
        "finding_id": "BR-R-0001",
        "reviewer": "o@example.com",
        "correction": None,
        "created_at": datetime(2026, 12, 23, tzinfo=UTC),
    }
    with pytest.raises(ValueError):
        Review(decision="rejected", reason=reason, **kwargs)
    assert Review(decision="rejected", reason="Wrong table.", **kwargs).reason == "Wrong table."


@pytest.mark.rule("BR-HR-04")
def test_the_effective_view_overlays_corrections_and_leaves_the_original_alone() -> None:
    original = stored()
    reviews: list[dict[str, Any]] = [
        {"correction": None},
        {"correction": {"claim": "First fix."}},
        {"correction": {"claim": "Second fix.", "payload": {**RULE, "action": "b"}}},
    ]
    view = rv.effective_view(original, reviews)
    assert view["claim"] == "Second fix." and view["payload"]["action"] == "b"
    assert original["claim"] == "Original claim." and original["payload"] == RULE
    assert view["confidence"] == "Certain"
    assert rv.effective_view(original, []) == original


@pytest.mark.rule("BR-HR-04")
def test_a_valid_correction_passes_without_a_snapshot() -> None:
    rv.validate_correction(stored(), {"claim": "Better claim."}, None)
    rv.validate_correction(stored(), {"payload": {**RULE, "action": "new"}}, None)


@pytest.mark.parametrize(
    "correction",
    [
        {},
        {"confidence": "Guessing"},
        {"evidence": []},
        {"status": "Verified"},
        {"claim": ""},
        {"payload": {**RULE, "action": ""}},
        {"payload": {"condition": "c"}},
    ],
)
def test_a_correction_must_be_a_valid_change_to_claim_or_payload(
    correction: dict[str, Any],
) -> None:
    with pytest.raises(InvalidReview):
        rv.validate_correction(stored(), correction, None)


def test_a_correction_that_breaks_a_rule_names_the_check_not_the_value() -> None:
    with pytest.raises(InvalidReview) as raised:
        rv.validate_correction(
            stored(), {"payload": {**RULE, "action": "SECRET-123", "outcome": ""}}, None
        )
    assert "V9" in str(raised.value) and "SECRET-123" not in str(raised.value)


def test_a_corrected_declaration_is_checked_against_the_ddl_or_unavailable() -> None:
    finding = stored(
        agent="database_discovery", payload=relationship(False), confidence="Guessing", gap="g"
    )
    with pytest.raises(CheckUnavailable):  # fail closed: nothing to check "declared" against
        rv.validate_correction(finding, {"payload": relationship(True)}, None)
    snapshot = SnapshotAccess(
        lambda path: "x\ny\n" if path == "A.java" else None,
        lambda: extract_schema([("s.sql", DDL)]),
    )
    # The cited lines of the stored evidence do not hash to the fake hash, so V7 speaks first.
    with pytest.raises(InvalidReview, match="V7"):
        rv.validate_correction(finding, {"payload": relationship(True)}, snapshot)
    rv.validate_correction(finding, {"payload": relationship(False)}, None)
