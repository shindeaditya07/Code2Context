"""Typed domain errors for finding validation (AGENTS.md section 3, spec section 11).

The findings-store tool (3.3) maps these to coded tool errors: `RuleViolation` to
`E_RULE_VIOLATION:<check>`, `CheckUnavailable` to `E_CHECK_UNAVAILABLE`. Messages are one line, name
fields and checks, and never repeat submitted values or source text (AGENTS.md section 9).
"""

from dataclasses import dataclass


@dataclass(frozen=True)
class Violation:
    """One failed check: the check name (`V1` to `V11`) and a one-line, actionable detail."""

    check: str
    detail: str


class RuleViolation(Exception):
    """A submitted finding broke a rule. The agent may correct it and retry (spec section 11)."""

    def __init__(self, violation: Violation) -> None:
        super().__init__(f"{violation.check}: {violation.detail}")
        self.violation = violation

    @property
    def code(self) -> str:
        return f"E_RULE_VIOLATION:{self.violation.check}"


class CheckUnavailable(Exception):
    """A check could not run. Fail closed: the finding is rejected, never passed (invariant 4)."""

    code = "E_CHECK_UNAVAILABLE"

    def __init__(self, check: str, reason: str) -> None:
        super().__init__(f"{check}: {reason}")
        self.check = check


class InvalidFindingInput(Exception):
    """The submission does not have the shape of `create_finding`'s input at all (unknown or
    missing fields, wrong types, an agent-supplied `id` or `snapshot_id`). It is rejected."""

    code = "E_INVALID_INPUT"


class ReviewError(Exception):
    """Base of the review service's errors. The API maps each subclass to one HTTP status
    (services/api/exception_handlers.py, Phase 5); none carries source text."""


class NotAReviewer(ReviewError):
    """The actor does not hold the Reviewer role (BR-HR-02). HTTP 403."""


class FindingNotFound(ReviewError):
    """No such finding in the snapshot. HTTP 404."""


class InvalidTransition(ReviewError):
    """The decision is not allowed from the finding's current status (BR-HR-01). HTTP 409."""

    def __init__(self, status: str, decision: str) -> None:
        super().__init__(f"a finding that is {status} cannot move to {decision}")
        self.status = status
        self.decision = decision


class InvalidReview(ReviewError):
    """The review itself is malformed: a rejection without a reason (BR-HR-03), or a correction
    that is not a valid claim or payload. HTTP 422."""
