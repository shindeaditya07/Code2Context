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
