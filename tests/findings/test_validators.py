"""Validators V1 to V11 (spec section 11). Each check is tested alone and through
`validate_new_finding`; the seeded corpora are exercised in tests/evals."""

import copy
from collections.abc import Mapping
from typing import Any

import pytest

from services.api.findings import evidence as ev
from services.api.findings import validators as v
from services.api.findings.errors import (
    CheckUnavailable,
    InvalidFindingInput,
    RuleViolation,
    Violation,
)
from services.api.indexing.ddl import SchemaModel, extract_schema

FILE = "src/A.java"
TEXT = "line one\nline two\nline three\nline four\n"
SQL = "db/schema.sql"
DDL = """
CREATE TABLE customer (customer_id BIGINT PRIMARY KEY, name VARCHAR(10));
CREATE TABLE orders (
    order_id BIGINT PRIMARY KEY,
    customer_id BIGINT,
    FOREIGN KEY (customer_id) REFERENCES customer (customer_id)
);
CREATE TABLE ship (a INT, b INT, PRIMARY KEY (a, b));
CREATE TABLE ship_item (
    id INT PRIMARY KEY, a INT, b INT,
    CONSTRAINT fk_ship FOREIGN KEY (a, b) REFERENCES ship (a, b)
);
CREATE TABLE note (id INT PRIMARY KEY, order_id BIGINT);
ALTER TABLE note ADD CONSTRAINT fk_note FOREIGN KEY (order_id) REFERENCES orders (order_id);
CREATE TABLE lonely (id INT PRIMARY KEY, order_id BIGINT);
"""


def evidence_item(start: int = 1, end: int = 2, file: str = FILE) -> dict[str, Any]:
    return {
        "file": file,
        "start_line": start,
        "end_line": end,
        "content_hash": ev.hash_range(TEXT, start, end),
    }


def rule_payload() -> dict[str, Any]:
    return {"condition": "c", "action": "a", "outcome": "o", "rule_kind": "validation"}


def submission(**fields: Any) -> dict[str, Any]:
    base: dict[str, Any] = {
        "agent": "business_rules",
        "agent_version": "0.1.0",
        "kind": "code_fact",
        "claim": "A claim.",
        "confidence": "Certain",
        "gap": None,
        "missing_input": None,
        "evidence": [evidence_item()],
        "flags": [],
        "payload": rule_payload(),
    }
    return {**base, **fields}


def relationship(**fields: Any) -> dict[str, Any]:
    payload = {
        "object": "relationship",
        "from_table": "orders",
        "from_columns": ["customer_id"],
        "to_table": "customer",
        "to_columns": ["customer_id"],
        "declared": True,
        "basis": "foreign key",
    }
    return submission(agent="database_discovery", payload={**payload, **fields})


def table(name: str, entries: list[str]) -> dict[str, Any]:
    payload = {
        "object": "table",
        "name": name,
        "columns": ["id"],
        "primary_key": ["id"],
        "declared_foreign_keys": entries,
    }
    return submission(agent="database_discovery", payload=payload)


def snapshot(files: Mapping[str, str] | None = None, ddl: str | None = DDL) -> v.SnapshotAccess:
    texts = {FILE: TEXT, **(files or {})}

    def schema() -> SchemaModel:
        return extract_schema([(SQL, ddl)] if ddl is not None else [])

    return v.SnapshotAccess(texts.get, schema)


def draft(**fields: Any) -> v.FindingDraft:
    return v.parse_submission(submission(**fields))


def failing(check: str, raw: dict[str, Any], snap: v.SnapshotAccess | None = None) -> str:
    with pytest.raises(RuleViolation) as raised:
        v.validate_new_finding(raw, snap or snapshot())
    assert raised.value.violation.check == check
    assert raised.value.code == f"E_RULE_VIOLATION:{check}"
    return raised.value.violation.detail


def test_a_clean_finding_passes_and_returns_the_draft() -> None:
    result = v.validate_new_finding(submission(), snapshot())
    assert result.claim == "A claim."


# ---- V1 to V6: allowed combinations -------------------------------------------------------


@pytest.mark.rule("BR-P-01")
@pytest.mark.parametrize("confidence", ["Certain", "Likely", "Guessing"])
def test_v1_evidence_is_required_unless_unknown(confidence: str) -> None:
    d = draft(confidence=confidence, evidence=[], gap="g")
    assert d.evidence == []
    violation = v.check_v1(d)
    assert violation is not None and violation.check == "V1"


@pytest.mark.rule("BR-P-01")
def test_v1_unknown_may_have_no_evidence() -> None:
    assert v.check_v1(draft(confidence="Unknown", evidence=[], missing_input="m")) is None
    assert v.check_v1(draft()) is None


@pytest.mark.rule("BR-P-02")
@pytest.mark.parametrize("missing", [None, "", "   "])
def test_v2_unknown_needs_missing_input(missing: str | None) -> None:
    violation = v.check_v2(draft(confidence="Unknown", evidence=[], missing_input=missing))
    assert violation is not None and violation.check == "V2"
    assert "missing_input" in violation.detail


def test_v2_ignores_other_confidences() -> None:
    assert v.check_v2(draft()) is None
    assert v.check_v2(draft(confidence="Unknown", evidence=[], missing_input="m")) is None


@pytest.mark.parametrize(
    ("evidence", "gap"),
    [([], "gap"), ([evidence_item()], None), ([evidence_item()], "  ")],
)
def test_v3_guessing_needs_evidence_and_a_gap(evidence: list[Any], gap: str | None) -> None:
    violation = v.check_v3(draft(confidence="Guessing", evidence=evidence, gap=gap))
    assert violation is not None and violation.check == "V3"


def test_v3_accepts_guessing_with_evidence_and_gap() -> None:
    assert v.check_v3(draft(confidence="Guessing", gap="g")) is None
    assert v.check_v3(draft()) is None


def test_v4_likely_needs_two_independent_references() -> None:
    one = draft(confidence="Likely")
    overlapping = draft(confidence="Likely", evidence=[evidence_item(1, 3), evidence_item(2, 4)])
    for d in (one, overlapping):
        violation = v.check_v4(d)
        assert violation is not None and violation.check == "V4"


def test_v4_independent_by_line_range_or_by_file() -> None:
    apart = draft(confidence="Likely", evidence=[evidence_item(1, 1), evidence_item(3, 4)])
    other_file = draft(
        confidence="Likely", evidence=[evidence_item(1, 2), evidence_item(1, 2, "src/B.java")]
    )
    third_overlaps = draft(
        confidence="Likely",
        evidence=[evidence_item(1, 2), evidence_item(2, 3), evidence_item(4, 4)],
    )
    assert v.check_v4(apart) is None
    assert v.check_v4(other_file) is None
    assert v.check_v4(third_overlaps) is None  # one independent pair is enough
    assert v.check_v4(draft()) is None  # only Likely is constrained


@pytest.mark.rule("BR-CF-03")
def test_v5_business_intent_is_never_certain() -> None:
    violation = v.check_v5(draft(kind="business_intent"))
    assert violation is not None and violation.check == "V5"
    assert v.check_v5(draft(kind="business_intent", confidence="Guessing", gap="g")) is None
    failing("V5", submission(kind="business_intent"))


@pytest.mark.rule("BR-P-03")
def test_v6_an_inference_is_never_certain() -> None:
    violation = v.check_v6(draft(kind="inference"))
    assert violation is not None and violation.check == "V6"
    assert v.check_v6(draft(kind="inference", confidence="Guessing", gap="g")) is None
    failing("V6", submission(kind="inference"))


# ---- V7: evidence ------------------------------------------------------------------------


@pytest.mark.rule("BR-QA-04")
def test_v7_passes_when_every_reference_resolves() -> None:
    assert (
        v.check_v7(draft(evidence=[evidence_item(1, 1), evidence_item(3, 4)]), snapshot()) is None
    )


@pytest.mark.rule("BR-QA-04")
def test_v7_crlf_files_hash_the_same() -> None:
    crlf = TEXT.replace("\n", "\r\n")
    assert v.check_v7(draft(), snapshot({FILE: crlf})) is None


@pytest.mark.rule("BR-QA-04")
@pytest.mark.parametrize(
    ("mutation", "fragment"),
    [
        ({"file": "src/Missing.java"}, "not in the snapshot"),
        ({"start_line": 4, "end_line": 5}, "outside the file"),
        ({"content_hash": "sha256:" + "0" * 64}, "hash does not match"),
        ({"file": "../outside.txt"}, "outside the snapshot"),
        ({"file": "/etc/passwd"}, "outside the snapshot"),
        ({"file": "src\\A.java"}, "outside the snapshot"),
    ],
)
def test_v7_rejects_and_never_corrects(mutation: dict[str, Any], fragment: str) -> None:
    bad = {**evidence_item(), **mutation}
    detail = failing("V7", submission(evidence=[evidence_item(3, 3), bad]))
    assert fragment in detail
    assert detail.startswith("Evidence 2:")  # names the reference, never its value


@pytest.mark.rule("BR-QA-04")
def test_v7_a_reader_error_fails_closed() -> None:
    def broken(path: str) -> str | None:
        raise OSError("store down")

    snap = v.SnapshotAccess(broken, snapshot().schema)
    with pytest.raises(CheckUnavailable) as raised:
        v.validate_new_finding(submission(), snap)
    assert raised.value.code == "E_CHECK_UNAVAILABLE"
    assert raised.value.check == "V7"


@pytest.mark.rule("BR-QA-04")
@pytest.mark.parametrize(
    "bad",
    [
        {"file": "", "start_line": 1, "end_line": 1},
        {"start_line": 3, "end_line": 1},
        {"start_line": 0},
        {"content_hash": "md5:abc"},
        {"content_hash": 5},
    ],
)
def test_a_malformed_evidence_reference_is_a_v7_violation(bad: dict[str, Any]) -> None:
    detail = failing("V7", submission(evidence=[{**evidence_item(), **bad}]))
    assert "malformed" in detail


def test_evidence_that_is_not_a_list_is_a_v7_violation() -> None:
    failing("V7", submission(evidence="src/A.java:1-2"))


# ---- V8: status --------------------------------------------------------------------------


@pytest.mark.rule("BR-P-04")
@pytest.mark.parametrize("status", ["Verified", "Candidate", None, ""])
def test_v8_any_supplied_status_is_rejected(status: str | None) -> None:
    violation = v.check_v8(submission(status=status))
    assert violation == Violation("V8", "Remove status: a new finding is always Candidate.")
    failing("V8", submission(status=status))


@pytest.mark.rule("BR-P-04")
def test_v8_runs_before_anything_else() -> None:
    # Even a submission that is otherwise unparseable reports V8 first.
    failing("V8", {"status": "Verified"})


def test_v8_without_status_passes() -> None:
    assert v.check_v8(submission()) is None


# ---- V9, V10: payloads -------------------------------------------------------------------


@pytest.mark.parametrize("missing", ["condition", "action", "outcome"])
def test_v9_requires_condition_action_and_outcome(missing: str) -> None:
    payload = rule_payload()
    del payload[missing]
    detail = failing("V9", submission(payload=payload))
    assert missing in detail


@pytest.mark.parametrize("empty", ["condition", "action", "outcome"])
def test_v9_empty_values_are_rejected(empty: str) -> None:
    failing("V9", submission(payload={**rule_payload(), empty: ""}))


def test_v9_does_not_apply_to_other_agents() -> None:
    assert (
        v.check_v9(draft(agent="full_kt", payload={"section": "purpose", "references": []})) is None
    )


@pytest.mark.parametrize("declared", [None, "maybe", "true", 1, 0])
def test_v10_declared_must_be_a_boolean(declared: Any) -> None:
    failing("V10", relationship(declared=declared))


def test_v10_declared_missing_entirely() -> None:
    raw = relationship()
    del raw["payload"]["declared"]
    failing("V10", raw)


def test_v10_only_applies_to_relationships() -> None:
    assert v.check_v10(draft(agent="database_discovery", payload=table("t", [])["payload"])) is None
    assert v.check_v10(draft()) is None
    assert v.check_v10(draft(agent="database_discovery", payload=relationship()["payload"])) is None


def test_v10_leaves_other_relationship_errors_to_the_shape_check() -> None:
    raw = relationship()
    del raw["payload"]["basis"]
    assert v.check_v10(v.parse_submission(raw)) is None
    with pytest.raises(InvalidFindingInput):
        v.validate_new_finding(raw, snapshot())


# ---- V11: declared foreign keys ----------------------------------------------------------


@pytest.mark.rule("BR-P-01")
def test_v11_a_declared_relationship_matching_a_foreign_key_passes() -> None:
    assert v.check_v11(draft_of(relationship()), snapshot()) is None


@pytest.mark.parametrize(
    "mutation",
    [
        {"to_columns": ["name"]},
        {"from_columns": ["order_id"]},
        {"to_table": "orders", "to_columns": ["order_id"]},
        {"from_table": "lonely", "from_columns": ["order_id"], "to_table": "orders"},
    ],
)
def test_v11_a_declared_relationship_without_a_matching_key_is_rejected(
    mutation: dict[str, Any],
) -> None:
    detail = failing("V11", relationship(**mutation))
    assert "matches no foreign key" in detail


def test_v11_an_inferred_relationship_is_not_checked() -> None:
    raw = relationship(declared=False, from_table="lonely", from_columns=["order_id"])
    assert v.validate_new_finding({**raw, "confidence": "Certain"}, snapshot()) is not None


def test_v11_column_names_compare_case_insensitively_in_order() -> None:
    assert (
        v.check_v11(
            draft_of(relationship(from_table="ORDERS", from_columns=["CUSTOMER_ID"])), snapshot()
        )
        is None
    )
    composite = relationship(
        from_table="ship_item", from_columns=["a", "b"], to_table="ship", to_columns=["a", "b"]
    )
    assert v.check_v11(draft_of(composite), snapshot()) is None
    swapped = relationship(
        from_table="ship_item", from_columns=["b", "a"], to_table="ship", to_columns=["b", "a"]
    )
    failing("V11", swapped)
    partial = relationship(
        from_table="ship_item", from_columns=["a"], to_table="ship", to_columns=["a"]
    )
    failing("V11", partial)


def test_v11_a_foreign_key_added_by_alter_table_counts_as_declared() -> None:
    raw = relationship(
        from_table="note", from_columns=["order_id"], to_table="orders", to_columns=["order_id"]
    )
    assert v.check_v11(draft_of(raw), snapshot()) is None


def test_v11_table_entries_must_each_match() -> None:
    assert (
        v.check_v11(draft_of(table("orders", ["customer_id -> customer.customer_id"])), snapshot())
        is None
    )
    assert v.check_v11(draft_of(table("ship_item", ["a, b -> ship.a, b"])), snapshot()) is None
    assert v.check_v11(draft_of(table("customer", [])), snapshot()) is None
    detail = failing(
        "V11",
        table("orders", ["customer_id -> customer.customer_id", "order_id -> note.order_id"]),
    )
    assert detail.startswith("Foreign key 2 of orders")


@pytest.mark.parametrize(
    "entry",
    ["", "orders", "a -> ", "-> t.a", "a -> t", "a -> .a", "a,, b -> t.a, b", "a -> t.a -> u.b"],
)
def test_v11_entries_not_written_as_columns_arrow_table_columns_are_rejected(entry: str) -> None:
    detail = failing("V11", table("orders", [entry]))
    assert "not written as" in detail


def test_v11_parse_foreign_key_entry() -> None:
    assert v.parse_foreign_key_entry("A, b -> T.X, y") == (("a", "b"), "t", ("x", "y"))
    assert v.parse_foreign_key_entry("id -> public.customer.id") == (
        ("id",),
        "public.customer",
        ("id",),
    )
    assert v.parse_foreign_key_entry("no arrow") is None


@pytest.mark.rule("BR-P-01")
def test_v11_with_no_ddl_nothing_can_be_declared() -> None:
    failing("V11", relationship(), snapshot(ddl=None))
    failing("V11", table("orders", ["customer_id -> customer.customer_id"]), snapshot(ddl=None))


def test_v11_an_extractor_error_is_unavailable_never_a_pass() -> None:
    def broken() -> SchemaModel:
        raise RuntimeError("parser crashed")

    snap = v.SnapshotAccess(snapshot().read, broken)
    with pytest.raises(CheckUnavailable) as raised:
        v.validate_new_finding(relationship(), snap)
    assert raised.value.check == "V11"


def test_v11_unreadable_ddl_makes_absence_unknown() -> None:
    unreadable = DDL + "\nCREATE TABLE broken (id INT, ;;; FOREIGN KEY ((( ;\n"
    snap = snapshot(ddl=unreadable)
    assert snap.schema().unreadable  # the fixture really is unreadable
    missing = relationship(from_table="lonely", from_columns=["order_id"], to_table="orders")
    with pytest.raises(CheckUnavailable):
        v.validate_new_finding(missing, snap)
    # A key that is found stays valid: finding it does not depend on the unreadable statement.
    assert v.validate_new_finding(relationship(), snap) is not None


def test_v11_does_not_touch_the_schema_for_findings_that_claim_nothing() -> None:
    def forbidden() -> SchemaModel:
        raise AssertionError("schema must not be extracted")

    snap = v.SnapshotAccess(snapshot().read, forbidden)
    assert v.validate_new_finding(submission(), snap) is not None
    assert v.validate_new_finding(relationship(declared=False), snap) is not None
    assert v.validate_new_finding(table("customer", []), snap) is not None


def draft_of(raw: dict[str, Any]) -> v.FindingDraft:
    return v.parse_submission(raw)


# ---- shape and order ---------------------------------------------------------------------


@pytest.mark.parametrize(
    "mutate",
    [
        lambda r: r.pop("claim"),
        lambda r: r.update(claim=""),
        lambda r: r.update(agent="oracle"),
        lambda r: r.update(unexpected=1),
        lambda r: r.update(id="BR-R-0001"),
        lambda r: r.update(snapshot_id="snap_0000000000000001"),
        lambda r: r.update(flags=["made_up"]),
        lambda r: r.update(payload=[]),
    ],
)
def test_a_submission_not_shaped_like_a_finding_is_invalid_input(mutate: Any) -> None:
    raw = submission()
    mutate(raw)
    with pytest.raises(InvalidFindingInput) as raised:
        v.validate_new_finding(raw, snapshot())
    assert raised.value.code == "E_INVALID_INPUT"


def test_invalid_input_names_fields_never_values() -> None:
    raw = submission(claim="", unexpected="SECRET-VALUE-123")
    with pytest.raises(InvalidFindingInput) as raised:
        v.validate_new_finding(raw, snapshot())
    assert "SECRET-VALUE-123" not in str(raised.value)
    assert "claim" in str(raised.value)


def test_rule_detail_never_repeats_submitted_text() -> None:
    detail = failing("V9", submission(payload={**rule_payload(), "action": ""}))
    assert "a" != detail  # sanity
    raw = submission(payload={**rule_payload(), "condition": "SECRET-VALUE-123", "outcome": ""})
    assert "SECRET-VALUE-123" not in failing("V9", raw)


@pytest.mark.parametrize(
    ("agent", "payload"),
    [
        ("integration", {"system": "x"}),
        (
            "architecture",
            {
                "component": "c",
                "layer": "l",
                "depends_on": [],
                "origin": "detected",
                "pattern": "p",
                "pattern_basis": None,
            },
        ),
        ("full_kt", {"section": "nonsense", "references": []}),
        ("database_discovery", {"object": "table"}),
    ],
)
def test_other_agents_payload_errors_are_invalid_input(agent: str, payload: dict[str, Any]) -> None:
    with pytest.raises(InvalidFindingInput):
        v.validate_new_finding(submission(agent=agent, payload=payload), snapshot())


def test_valid_payloads_of_the_other_agents_pass() -> None:
    integration = {
        "system": "gateway",
        "direction": "outbound",
        "protocol": "https",
        "data_exchanged": "payments",
        "config_location": FILE,
        "state": "active",
    }
    assert v.validate_new_finding(submission(agent="integration", payload=integration), snapshot())
    architecture: dict[str, Any] = {
        "component": "c",
        "layer": "l",
        "depends_on": [],
        "origin": "detected",
        "pattern": None,
        "pattern_basis": None,
    }
    assert v.validate_new_finding(
        submission(agent="architecture", payload=architecture), snapshot()
    )
    full_kt = {"section": "purpose", "references": []}
    assert v.validate_new_finding(submission(agent="full_kt", payload=full_kt), snapshot())


def test_checks_run_in_a_fixed_order_and_stop_at_the_first_failure() -> None:
    raw = submission(
        kind="business_intent",  # V5
        evidence=[{**evidence_item(), "content_hash": "sha256:" + "0" * 64}],  # V7
        payload={**rule_payload(), "action": ""},  # V9
    )
    failing("V5", raw)
    raw["kind"] = "code_fact"
    failing("V9", raw)
    raw["payload"] = rule_payload()
    failing("V7", raw)


def test_validation_does_not_mutate_the_submission() -> None:
    raw = submission()
    before = copy.deepcopy(raw)
    v.validate_new_finding(raw, snapshot())
    assert raw == before


def test_violation_and_errors_carry_codes() -> None:
    error = RuleViolation(Violation("V3", "detail"))
    assert str(error) == "V3: detail"
    assert error.code == "E_RULE_VIOLATION:V3"
    assert str(CheckUnavailable("V7", "why")) == "V7: why"
