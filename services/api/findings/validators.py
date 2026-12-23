"""Validators V1 to V11 for a new finding (spec section 11, AGENTS.md section 6).

Each check is a named, synchronous function that returns a `Violation` or `None`. The pure checks
(V1 to V6, V8, V9, V10) read only the submission. V7 and V11 need the snapshot, which they reach
through `SnapshotAccess`. `validate_new_finding` runs them in a fixed order and raises on the first
failure. Fail closed: a check that cannot run raises `CheckUnavailable`, and an error is never a
pass (invariant 4). Nothing here patches or corrects a finding (BR-QA-04).

Input is what an agent sends to `create_finding`: no `id`, `status` or `snapshot_id`
(mcp-tool-contracts.md section 4).
"""

from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass
from itertools import combinations

from pydantic import ValidationError

from services.api.findings.errors import (
    CheckUnavailable,
    InvalidFindingInput,
    RuleViolation,
    Violation,
)
from services.api.findings.evidence import verify_ref
from services.api.indexing.ddl import SchemaModel
from services.api.models.base import ContractModel, NonEmptyStr
from services.api.models.findings import (
    Agent,
    BusinessRulePayload,
    Confidence,
    DbRelationshipPayload,
    DbTablePayload,
    Evidence,
    Flag,
    Kind,
    independent,
    validate_payload,
)


class FindingDraft(ContractModel):
    """A submitted finding. It enforces shape only; the allowed combinations are the checks below,
    so each one can be tested and reported on its own."""

    agent: Agent
    agent_version: str
    kind: Kind
    claim: NonEmptyStr
    confidence: Confidence
    gap: str | None
    missing_input: str | None
    evidence: list[Evidence]
    flags: list[Flag]
    payload: dict[str, object]


@dataclass(frozen=True)
class SnapshotAccess:
    """What V7 and V11 may see of the snapshot. Both are read-only (BR-P-05).

    `read` returns the text of a snapshot file, or None when it does not exist.
    `schema` returns the deterministic DDL extraction (build-plan 2.5); it is only called when a
    finding makes a "declared" claim.
    """

    read: Callable[[str], str | None]
    schema: Callable[[], SchemaModel]


def check_v1(draft: FindingDraft) -> Violation | None:
    """V1 (BR-P-01): evidence is required unless confidence is Unknown."""
    if draft.confidence != "Unknown" and not draft.evidence:
        return Violation("V1", "Add at least one evidence reference, or set confidence to Unknown.")
    return None


def check_v2(draft: FindingDraft) -> Violation | None:
    """V2 (BR-P-02): Unknown must say which input would resolve it."""
    if draft.confidence == "Unknown" and not (draft.missing_input or "").strip():
        return Violation("V2", "Unknown requires a non-empty missing_input.")
    return None


def check_v3(draft: FindingDraft) -> Violation | None:
    """V3: Guessing needs at least one evidence reference and a non-empty gap."""
    if draft.confidence == "Guessing" and not (draft.evidence and (draft.gap or "").strip()):
        return Violation("V3", "Guessing requires at least one evidence reference and a gap.")
    return None


def check_v4(draft: FindingDraft) -> Violation | None:
    """V4: Likely needs at least two independent evidence references (different files, or
    non-overlapping line ranges in one file)."""
    if draft.confidence == "Likely" and not any(
        independent(a, b) for a, b in combinations(draft.evidence, 2)
    ):
        return Violation("V4", "Likely requires at least two independent evidence references.")
    return None


def check_v5(draft: FindingDraft) -> Violation | None:
    """V5 (BR-CF-03): business intent is at most Likely."""
    if draft.kind == "business_intent" and draft.confidence == "Certain":
        return Violation("V5", "business_intent can be at most Likely, never Certain.")
    return None


def check_v6(draft: FindingDraft) -> Violation | None:
    """V6 (BR-P-03): an inference is labelled and never Certain."""
    if draft.kind == "inference" and draft.confidence == "Certain":
        return Violation("V6", "An inference can be at most Likely, never Certain.")
    return None


_REF_PROBLEMS: dict[str, str] = {
    "unsafe_path": "the path is outside the snapshot.",
    "missing_file": "the file is not in the snapshot.",
    "range_outside": "the line range is outside the file.",
    "hash_mismatch": "the content hash does not match.",
}


def check_v7(draft: FindingDraft, snapshot: SnapshotAccess) -> Violation | None:
    """V7 (BR-QA-04): every evidence reference exists in the snapshot, its range lies inside the
    file, and its hash matches. The system never corrects a reference."""
    for number, item in enumerate(draft.evidence, 1):
        try:
            status = verify_ref(item, snapshot.read)
        except Exception as error:  # fail closed: any reader error means the check cannot run
            raise CheckUnavailable("V7", "the snapshot could not be read") from error
        if status != "ok":
            return Violation("V7", f"Evidence {number}: {_REF_PROBLEMS[status]}")
    return None


def check_v8(raw: Mapping[str, object]) -> Violation | None:
    """V8 (BR-P-04, OQ-10): a new finding is always Candidate, so a submission that supplies a
    `status` at all is rejected. Run on the raw submission, before parsing."""
    if "status" in raw:
        return Violation("V8", "Remove status: a new finding is always Candidate.")
    return None


def check_v9(draft: FindingDraft) -> Violation | None:
    """V9 (section 7.16): a Business Rules payload has a condition, an action and an outcome."""
    if draft.agent != "business_rules":
        return None
    try:
        BusinessRulePayload.model_validate(draft.payload)
    except ValidationError as error:
        fields = _locations(error)
        return Violation("V9", f"Business rule payload is invalid in: {fields}.")
    return None


def check_v10(draft: FindingDraft) -> Violation | None:
    """V10 (section 7.7): a relationship payload carries `declared`, as a boolean."""
    if draft.agent != "database_discovery" or draft.payload.get("object") != "relationship":
        return None
    try:
        DbRelationshipPayload.model_validate(draft.payload)
    except ValidationError as error:
        if any(tuple(e["loc"]) == ("declared",) for e in error.errors()):
            return Violation("V10", "A relationship needs declared as true or false.")
    return None


ForeignKeyKey = tuple[str, tuple[str, ...], str, tuple[str, ...]]
"""(table, columns, referenced table, referenced columns), lower-cased."""


def _normalise(columns: Iterable[str]) -> tuple[str, ...]:
    return tuple(c.strip().lower() for c in columns)


def parse_foreign_key_entry(entry: str) -> tuple[tuple[str, ...], str, tuple[str, ...]] | None:
    """Parse `"a, b -> table.x, y"` into (columns, table, ref columns), lower-cased.

    A schema-qualified table keeps its dots: the column after the last dot of the first reference
    is the first referenced column. Returns None when the entry does not have this shape.
    """
    left, arrow, right = entry.partition("->")
    if not arrow or "->" in right:
        return None
    columns = [c.strip().lower() for c in left.split(",")]
    refs = [c.strip().lower() for c in right.split(",")]
    table, _, first = refs[0].rpartition(".")
    ref_columns = [first, *refs[1:]]
    if not table or not all(columns) or not all(ref_columns):
        return None
    return tuple(columns), table, tuple(ref_columns)


def check_v11(draft: FindingDraft, snapshot: SnapshotAccess) -> Violation | None:
    """V11 (OQ-11, section 7.7): every `declared: true` relationship and every
    `declared_foreign_keys` entry matches a foreign key the DDL extractor finds in the snapshot.
    With no DDL nothing can be declared.

    Columns are compared in order, case-insensitively. A claim whose target columns cannot be
    verified (the extractor found no primary key to resolve them) does not match.
    """
    claims = _declared_claims(draft)
    if not claims:
        return None
    try:
        model = snapshot.schema()
    except Exception as error:  # fail closed: an extractor error is never "no foreign key"
        raise CheckUnavailable("V11", "the DDL extractor failed") from error
    found = {
        (t.name.lower(), _normalise(fk.columns), fk.ref_table.lower(), _normalise(fk.ref_columns))
        for t in model.tables
        for fk in t.foreign_keys
    }
    for label, key in claims:
        if key is None:
            return Violation("V11", f"{label} is not written as 'columns -> table.columns'.")
        if key not in found:
            if model.unreadable:
                # A statement the parser could not read may hold this key, so absence is unknown.
                raise CheckUnavailable("V11", "some DDL could not be parsed")
            return Violation("V11", f"{label} matches no foreign key declared in the snapshot DDL.")
    return None


def _declared_claims(draft: FindingDraft) -> list[tuple[str, ForeignKeyKey | None]]:
    if draft.agent != "database_discovery":
        return []
    payload = draft.payload
    if payload.get("object") == "relationship":
        relationship = DbRelationshipPayload.model_validate(payload)
        if not relationship.declared:
            return []
        key = (
            relationship.from_table.lower(),
            _normalise(relationship.from_columns),
            relationship.to_table.lower(),
            _normalise(relationship.to_columns),
        )
        return [(f"Relationship {relationship.from_table} -> {relationship.to_table}", key)]
    table = DbTablePayload.model_validate(payload)
    claims: list[tuple[str, ForeignKeyKey | None]] = []
    for number, entry in enumerate(table.declared_foreign_keys, 1):
        parsed = parse_foreign_key_entry(entry)
        entry_key = None if parsed is None else (table.name.lower(), *parsed)
        claims.append((f"Foreign key {number} of {table.name}", entry_key))
    return claims


def _locations(error: ValidationError) -> str:
    """Field names only, never the submitted values (AGENTS.md section 5)."""
    return ", ".join(
        sorted({".".join(str(p) for p in e["loc"]) or "(root)" for e in error.errors()})
    )


def parse_submission(raw: Mapping[str, object]) -> FindingDraft:
    """Shape check. A malformed evidence reference is a V7 violation (it cannot resolve); any
    other shape problem raises `InvalidFindingInput`."""
    try:
        return FindingDraft.model_validate(dict(raw))
    except ValidationError as error:
        problems = error.errors()
        if all(p["loc"][:1] == ("evidence",) for p in problems):
            raise RuleViolation(
                Violation("V7", f"Evidence is malformed in: {_locations(error)}.")
            ) from error
        raise InvalidFindingInput(f"Invalid fields: {_locations(error)}.") from error


def check_payload_shape(draft: FindingDraft) -> None:
    """The payload must match its agent's model (data-contract.md). V9 and V10 have already named
    the two cases the spec lists; anything else wrong with a payload is an invalid input."""
    try:
        validate_payload(draft.agent, draft.payload)
    except ValidationError as error:
        raise InvalidFindingInput(f"Invalid payload fields: {_locations(error)}.") from error


PURE_CHECKS: tuple[Callable[[FindingDraft], Violation | None], ...] = (
    check_v1,
    check_v2,
    check_v3,
    check_v4,
    check_v5,
    check_v6,
    check_v9,
    check_v10,
)


def validate_submission(raw: Mapping[str, object]) -> FindingDraft:
    """The checks that need no snapshot: V8, shape, V1 to V6, V9, V10 and the payload shape.

    Split out so an async caller can fetch only the snapshot data the later checks need.
    """
    violation = check_v8(raw)
    if violation is not None:
        raise RuleViolation(violation)
    draft = parse_submission(raw)
    for check in PURE_CHECKS:
        violation = check(draft)
        if violation is not None:
            raise RuleViolation(violation)
    check_payload_shape(draft)
    return draft


def claims_declared(draft: FindingDraft) -> bool:
    """True when V11 will need the DDL extraction for this finding."""
    return bool(_declared_claims(draft))


def verify_against_snapshot(draft: FindingDraft, snapshot: SnapshotAccess) -> None:
    """V7 then V11, the two checks that read the snapshot."""
    for needs_snapshot in (check_v7, check_v11):
        violation = needs_snapshot(draft, snapshot)
        if violation is not None:
            raise RuleViolation(violation)


def validate_new_finding(raw: Mapping[str, object], snapshot: SnapshotAccess) -> FindingDraft:
    """Run V1 to V11 on what an agent submitted; return the validated draft or raise.

    Raises `RuleViolation` on the first failed check, `CheckUnavailable` when a check cannot run,
    and `InvalidFindingInput` when the submission is not shaped like a finding.
    """
    draft = validate_submission(raw)
    verify_against_snapshot(draft, snapshot)
    return draft
