from typing import Any

import pytest
from pydantic import ValidationError

from services.api.models import Evidence, Finding

H = "sha256:" + "a" * 64


def ev(file: str = "A.java", start: int = 1, end: int = 3) -> dict[str, Any]:
    return {"file": file, "start_line": start, "end_line": end, "content_hash": H}


def finding(**over: Any) -> dict[str, Any]:
    base: dict[str, Any] = {
        "id": "BR-R-0001",
        "agent": "business_rules",
        "agent_version": "0.1.0",
        "snapshot_id": "snap_0123456789abcdef",
        "kind": "code_fact",
        "claim": "Orders over 100 get free shipping.",
        "confidence": "Certain",
        "gap": None,
        "missing_input": None,
        "evidence": [ev()],
        "status": "Candidate",
        "flags": [],
        "payload": {
            "condition": "total > 100",
            "action": "set shipping to 0",
            "outcome": "free shipping",
            "rule_kind": "calculation",
        },
    }
    base.update(over)
    return base


def test_valid_certain_code_fact_loads() -> None:
    assert Finding.model_validate(finding()).id == "BR-R-0001"


@pytest.mark.rule("BR-CF-03")
@pytest.mark.parametrize("kind", ["business_intent", "inference"])
def test_certain_rejects_non_code_fact(kind: str) -> None:
    with pytest.raises(ValidationError):
        Finding.model_validate(finding(kind=kind))


@pytest.mark.rule("BR-P-01")
@pytest.mark.parametrize("confidence", ["Certain", "Guessing"])
def test_no_evidence_rejected_unless_unknown(confidence: str) -> None:
    with pytest.raises(ValidationError):
        Finding.model_validate(finding(confidence=confidence, gap="g", evidence=[]))


@pytest.mark.rule("BR-P-02")
def test_unknown_needs_missing_input_but_not_evidence() -> None:
    ok = finding(confidence="Unknown", evidence=[], missing_input="the batch config")
    assert Finding.model_validate(ok).confidence == "Unknown"
    with pytest.raises(ValidationError):
        Finding.model_validate(finding(confidence="Unknown", evidence=[]))


def test_likely_needs_two_independent_evidence() -> None:
    one = finding(confidence="Likely")
    overlapping = finding(confidence="Likely", evidence=[ev(start=1, end=5), ev(start=5, end=9)])
    with pytest.raises(ValidationError):
        Finding.model_validate(one)
    with pytest.raises(ValidationError):
        Finding.model_validate(overlapping)
    for good in (
        finding(confidence="Likely", evidence=[ev(start=1, end=4), ev(start=5, end=9)]),
        finding(confidence="Likely", evidence=[ev("A.java"), ev("B.java")]),
    ):
        Finding.model_validate(good)


def test_guessing_needs_gap() -> None:
    with pytest.raises(ValidationError):
        Finding.model_validate(finding(confidence="Guessing"))
    Finding.model_validate(finding(confidence="Guessing", gap="no caller found"))


def test_unknown_fields_and_bad_enums_rejected() -> None:
    with pytest.raises(ValidationError):
        Finding.model_validate(finding(extra_field=1))
    with pytest.raises(ValidationError):
        Finding.model_validate(finding(status="Approved"))


def test_payload_must_match_agent() -> None:
    with pytest.raises(ValidationError):
        Finding.model_validate(finding(payload={"condition": "x"}))


def test_relationship_requires_declared_flag() -> None:
    payload: dict[str, Any] = {
        "object": "relationship",
        "from_table": "ORDERS",
        "from_columns": ["CUST_ID"],
        "to_table": "CUSTOMER",
        "to_columns": ["ID"],
        "basis": "column naming",
    }
    with pytest.raises(ValidationError):
        Finding.model_validate(finding(agent="database_discovery", id="DB-T-0001", payload=payload))
    Finding.model_validate(
        finding(agent="database_discovery", id="DB-T-0001", payload={**payload, "declared": False})
    )


def test_architecture_pattern_needs_basis() -> None:
    payload: dict[str, Any] = {
        "component": "OrderService",
        "layer": "service",
        "depends_on": [],
        "origin": "detected",
        "pattern": "CQRS",
        "pattern_basis": None,
    }
    with pytest.raises(ValidationError):
        Finding.model_validate(finding(agent="architecture", id="AR-C-0001", payload=payload))


def test_evidence_line_order() -> None:
    with pytest.raises(ValidationError):
        Evidence.model_validate(ev(start=5, end=2))


def test_finding_id_format() -> None:
    with pytest.raises(ValidationError):
        Finding.model_validate(finding(id="BR-R-1"))
