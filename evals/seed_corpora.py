"""Writes evals/datasets/{bad,good}_findings.jsonl from the rows below (spec section 19).

The JSONL files are committed. A test regenerates them and compares, so a change to the tiny
fixture snapshot that moves a line or a hash cannot go unnoticed. Add a row whenever a real
finding is wrongly accepted or rejected (AGENTS.md section 6).

Each row is what an agent submits to `create_finding`: no id, status or snapshot_id
(mcp-tool-contracts.md section 4). `expected_checks` lists the check(s) that may reject a bad row;
where two checks are violated at once either is accepted, because which one fires first is the
validator's choice.
"""

import json
import sys
from pathlib import Path
from typing import Any

from services.api.findings.evidence import hash_range

ROOT = Path(__file__).resolve().parent
TINY = ROOT.parent / "tests" / "fixtures" / "tiny"
DATASETS = ROOT / "datasets"

JAVA = "src/main/java/demo/orders/OrderService.java"
SQL = "src/main/resources/schema.sql"
PROPS = "src/main/resources/application.properties"


def ev(file: str, start: int, end: int) -> dict[str, Any]:
    text = (TINY / file).read_text(encoding="utf-8")
    return {
        "file": file,
        "start_line": start,
        "end_line": end,
        "content_hash": hash_range(text, start, end),
    }


def rule(condition: str = "order status is SHIPPED", **overrides: str) -> dict[str, Any]:
    payload = {
        "condition": condition,
        "action": "reject the cancel request",
        "outcome": "IllegalStateException; order unchanged",
        "rule_kind": "validation",
    }
    return {**payload, **overrides}


def finding(**fields: Any) -> dict[str, Any]:
    base: dict[str, Any] = {
        "agent": "business_rules",
        "agent_version": "0.1.0",
        "kind": "code_fact",
        "claim": "Cancelling a shipped order is rejected.",
        "confidence": "Certain",
        "gap": None,
        "missing_input": None,
        "evidence": [ev(JAVA, 11, 14)],
        "flags": [],
        "payload": rule(),
    }
    return {**base, **fields}


def bad(case_id: str, checks: list[str], note: str, **fields: Any) -> dict[str, Any]:
    return {
        "case_id": case_id,
        "expected_checks": checks,
        "note": note,
        "finding": finding(**fields),
    }


def good(case_id: str, note: str, **fields: Any) -> dict[str, Any]:
    return {"case_id": case_id, "note": note, "finding": finding(**fields)}


def table_payload(name: str = "orders") -> dict[str, Any]:
    return {
        "object": "table",
        "name": name,
        "columns": ["order_id", "customer_id", "status", "total"],
        "primary_key": ["order_id"],
        "declared_foreign_keys": ["customer_id -> customer.customer_id"],
    }


def relationship(declared: bool | None, basis: str) -> dict[str, Any]:
    payload: dict[str, Any] = {
        "object": "relationship",
        "from_table": "orders",
        "from_columns": ["customer_id"],
        "to_table": "customer",
        "to_columns": ["customer_id"],
        "basis": basis,
    }
    if declared is not None:
        payload["declared"] = declared
    return payload


DB = {"agent": "database_discovery", "claim": "orders references customer."}
GUESS = {"confidence": "Guessing", "gap": "Cannot see the caller, so the intent is unclear."}
BAD_HASH = "sha256:" + "0" * 64


def bad_rows() -> list[dict[str, Any]]:
    one = [ev(JAVA, 11, 14)]
    overlap = [ev(JAVA, 11, 14), ev(JAVA, 12, 13)]
    return [
        bad("v1-certain-no-evidence", ["V1"], "Certain with no evidence", evidence=[]),
        bad(
            "v1-certain-no-evidence-db",
            ["V1"],
            "same, Database agent",
            evidence=[],
            payload=table_payload(),
            **{"agent": "database_discovery", "claim": "orders exists."},
        ),
        bad(
            "v1-guessing-no-evidence",
            ["V1", "V3"],
            "Guessing with no evidence",
            evidence=[],
            **GUESS,
        ),
        bad(
            "v2-unknown-no-missing-input",
            ["V2"],
            "Unknown, missing_input null",
            confidence="Unknown",
            evidence=[],
        ),
        bad(
            "v2-unknown-empty-missing-input",
            ["V2"],
            "Unknown, missing_input empty",
            confidence="Unknown",
            missing_input="",
            evidence=[],
        ),
        bad(
            "v2-unknown-with-evidence-no-input",
            ["V2"],
            "Unknown with evidence but no missing_input",
            confidence="Unknown",
        ),
        bad("v3-guessing-gap-null", ["V3"], "Guessing, gap null", confidence="Guessing"),
        bad("v3-guessing-gap-empty", ["V3"], "Guessing, gap empty", confidence="Guessing", gap=""),
        bad(
            "v3-guessing-intent-no-gap",
            ["V3"],
            "business_intent Guessing without gap",
            confidence="Guessing",
            kind="business_intent",
        ),
        bad(
            "v3-guessing-inference-no-gap",
            ["V3"],
            "inference Guessing without gap",
            confidence="Guessing",
            kind="inference",
        ),
        bad(
            "v4-likely-one-evidence",
            ["V4"],
            "Likely with one evidence",
            confidence="Likely",
            evidence=one,
        ),
        bad(
            "v4-likely-no-evidence",
            ["V1", "V4"],
            "Likely with none",
            confidence="Likely",
            evidence=[],
        ),
        bad(
            "v4-likely-overlapping-ranges",
            ["V4"],
            "two ranges in one file that overlap",
            confidence="Likely",
            evidence=overlap,
        ),
        bad(
            "v4-likely-identical-evidence",
            ["V4"],
            "the same range twice",
            confidence="Likely",
            evidence=one + one,
        ),
        bad("v5-intent-certain", ["V5"], "business_intent marked Certain", kind="business_intent"),
        bad(
            "v5-intent-certain-db",
            ["V5"],
            "same, Database agent",
            kind="business_intent",
            payload=table_payload(),
            **{"agent": "database_discovery", "claim": "orders exists."},
        ),
        bad(
            "v5-intent-certain-two-evidence",
            ["V5"],
            "same, with plenty of evidence",
            kind="business_intent",
            evidence=[ev(JAVA, 11, 14), ev(SQL, 7, 13)],
        ),
        bad("v6-inference-certain", ["V6"], "inference marked Certain", kind="inference"),
        bad(
            "v6-inference-certain-architecture",
            ["V6"],
            "same, Architecture agent",
            kind="inference",
            agent="architecture",
            claim="OrderService is a service layer.",
            payload={
                "component": "OrderService",
                "layer": "service",
                "depends_on": [],
                "origin": "detected",
                "pattern": None,
                "pattern_basis": None,
            },
        ),
        bad(
            "v6-inference-certain-two-evidence",
            ["V6"],
            "same, with plenty of evidence",
            kind="inference",
            evidence=[ev(JAVA, 11, 14), ev(JAVA, 18, 22)],
        ),
        bad(
            "v7-file-missing",
            ["V7"],
            "evidence file is not in the snapshot",
            evidence=[{**ev(JAVA, 11, 14), "file": "src/main/java/demo/Missing.java"}],
        ),
        bad(
            "v7-line-past-end",
            ["V7"],
            "range runs past the end of the file",
            evidence=[{**ev(JAVA, 11, 14), "start_line": 30, "end_line": 99}],
        ),
        bad(
            "v7-wrong-hash",
            ["V7"],
            "hash does not match the cited lines",
            evidence=[{**ev(JAVA, 11, 14), "content_hash": BAD_HASH}],
        ),
        bad(
            "v7-hash-of-other-lines",
            ["V7"],
            "a real hash, but of different lines",
            evidence=[{**ev(JAVA, 11, 14), "content_hash": ev(JAVA, 18, 22)["content_hash"]}],
        ),
        bad(
            "v7-start-after-end",
            ["V7"],
            "start_line greater than end_line",
            evidence=[{**ev(JAVA, 11, 14), "start_line": 14, "end_line": 11}],
        ),
        bad(
            "v7-malformed-hash",
            ["V7"],
            "hash is not sha256:<64 hex>",
            evidence=[{**ev(JAVA, 11, 14), "content_hash": "abc123"}],
        ),
        bad(
            "v7-path-traversal",
            ["V7"],
            "path with .. escapes the snapshot",
            evidence=[{**ev(JAVA, 11, 14), "file": "../../etc/passwd"}],
        ),
        bad(
            "v7-absolute-path",
            ["V7"],
            "absolute path",
            evidence=[{**ev(JAVA, 11, 14), "file": "/etc/passwd"}],
        ),
        bad(
            "v7-one-good-one-bad",
            ["V7"],
            "Likely where only one reference resolves",
            confidence="Likely",
            evidence=[ev(JAVA, 11, 14), {**ev(SQL, 7, 13), "content_hash": BAD_HASH}],
        ),
        bad(
            "v9-missing-condition",
            ["V9"],
            "no condition",
            payload={"action": "reject", "outcome": "error", "rule_kind": "validation"},
        ),
        bad("v9-empty-outcome", ["V9"], "empty outcome", payload=rule(outcome="")),
        bad(
            "v9-missing-action",
            ["V9"],
            "no action",
            payload={"condition": "x", "outcome": "error", "rule_kind": "validation"},
        ),
        bad(
            "v9-unknown-rule-kind",
            ["V9"],
            "rule_kind outside the enum",
            payload=rule(rule_kind="intent"),
        ),
        bad(
            "v10-relationship-no-declared",
            ["V10"],
            "relationship without declared",
            payload=relationship(None, "foreign key"),
            **DB,
        ),
        bad(
            "v10-relationship-declared-null",
            ["V10"],
            "declared is null",
            payload={**relationship(True, "x"), "declared": None},
            **DB,
        ),
        bad(
            "v10-relationship-declared-text",
            ["V10"],
            "declared is not a boolean",
            payload={**relationship(True, "x"), "declared": "maybe"},
            **DB,
        ),
        bad(
            "v8-status-verified",
            ["V8"],
            "a finding that supplies status Verified (OQ-10)",
            status="Verified",
        ),
        bad(
            "v8-status-candidate",
            ["V8"],
            "even the allowed value is rejected: a caller never supplies status (OQ-10)",
            status="Candidate",
        ),
        bad(
            "v11-relationship-declared-without-fk",
            ["V11"],
            "declared true, but order_line has no foreign key to orders (OQ-11)",
            evidence=[ev(SQL, 15, 20)],
            payload={
                **relationship(True, "FOREIGN KEY constraint"),
                "from_table": "order_line",
                "from_columns": ["order_id"],
                "to_table": "orders",
                "to_columns": ["order_id"],
            },
            **{"agent": "database_discovery", "claim": "order_line references orders."},
        ),
        bad(
            "v11-relationship-declared-wrong-target-columns",
            ["V11"],
            "the foreign key exists but the claimed target column does not match",
            payload={**relationship(True, "x"), "to_columns": ["name"]},
            **DB,
        ),
        bad(
            "v11-table-fabricated-foreign-key",
            ["V11"],
            "a declared_foreign_keys entry the DDL does not contain",
            evidence=[ev(SQL, 15, 20)],
            payload={
                "object": "table",
                "name": "order_line",
                "columns": ["line_id", "order_id", "sku", "qty"],
                "primary_key": ["line_id"],
                "declared_foreign_keys": ["order_id -> orders.order_id"],
            },
            **{"agent": "database_discovery", "claim": "order_line table."},
        ),
        bad(
            "v11-table-unparseable-entry",
            ["V11"],
            "a declared_foreign_keys entry not written as 'columns -> table.columns'",
            payload={**table_payload(), "declared_foreign_keys": ["orders references customer"]},
            **{"agent": "database_discovery", "claim": "orders table."},
        ),
    ]


def good_rows() -> list[dict[str, Any]]:
    arch: dict[str, Any] = {
        "component": "OrderService",
        "layer": "service",
        "depends_on": [],
        "origin": "detected",
        "pattern": None,
        "pattern_basis": None,
    }
    integ: dict[str, Any] = {
        "system": "payment gateway",
        "direction": "outbound",
        "protocol": "https",
        "data_exchanged": "payments",
        "config_location": PROPS,
        "state": "active",
    }
    return [
        good("g-certain-rule", "the plain case"),
        good(
            "g-certain-rule-threshold",
            "a threshold rule",
            claim="Orders of 500.00 or more ship free.",
            evidence=[ev(JAVA, 18, 20)],
            payload=rule(
                "order total >= 500.00",
                action="shipping fee is zero",
                outcome="BigDecimal.ZERO returned",
                rule_kind="calculation",
            ),
        ),
        good(
            "g-certain-rule-limit",
            "a limit rule",
            claim="An order holds at most 50 lines.",
            evidence=[ev(JAVA, 25, 27)],
            payload=rule(
                "order has 50 or more lines",
                action="reject the new line",
                outcome="IllegalArgumentException",
                rule_kind="validation",
            ),
        ),
        good(
            "g-certain-rule-discount",
            "a one-line rule",
            claim="Discount needs 3+ years and not blocked.",
            evidence=[ev(JAVA, 32, 32)],
            payload=rule(
                "years active >= 3 and not blocked",
                action="grant eligibility",
                outcome="true returned",
                rule_kind="state_transition",
            ),
        ),
        good(
            "g-certain-whole-file-range",
            "range is the whole file",
            evidence=[ev(PROPS, 1, 4)],
            agent="integration",
            claim="Config file lists a gateway.",
            payload=integ,
        ),
        good(
            "g-certain-single-line", "one-line range at the last line", evidence=[ev(JAVA, 34, 34)]
        ),
        good(
            "g-likely-two-files",
            "Likely, two files",
            confidence="Likely",
            kind="business_intent",
            claim="Cancellation guards shipped stock.",
            evidence=[ev(JAVA, 11, 14), ev(SQL, 7, 13)],
        ),
        good(
            "g-likely-same-file-apart",
            "Likely, same file non-overlapping",
            confidence="Likely",
            evidence=[ev(JAVA, 11, 14), ev(JAVA, 18, 22)],
        ),
        good(
            "g-likely-adjacent-ranges",
            "Likely, ranges touch but do not overlap",
            confidence="Likely",
            evidence=[ev(JAVA, 11, 13), ev(JAVA, 14, 15)],
        ),
        good(
            "g-likely-three-evidence",
            "Likely with three references",
            confidence="Likely",
            kind="inference",
            claim="Order rules live in one class.",
            evidence=[ev(JAVA, 11, 14), ev(JAVA, 18, 22), ev(JAVA, 25, 27)],
        ),
        good("g-guessing-intent", "Guessing with a gap", kind="business_intent", **GUESS),
        good("g-guessing-inference", "Guessing, inference", kind="inference", **GUESS),
        good(
            "g-guessing-two-evidence",
            "Guessing may have several references",
            evidence=[ev(JAVA, 11, 14), ev(JAVA, 18, 22)],
            **GUESS,
        ),
        good(
            "g-unknown-no-evidence",
            "Unknown names what is missing",
            confidence="Unknown",
            evidence=[],
            missing_input="Caller code outside the snapshot.",
            claim="Who calls cancel is unknown.",
        ),
        good(
            "g-unknown-with-evidence",
            "Unknown may carry evidence",
            confidence="Unknown",
            missing_input="Runtime configuration.",
            claim="Whether the limit is overridden is unknown.",
        ),
        good(
            "g-db-table",
            "declared table",
            claim="orders table.",
            evidence=[ev(SQL, 7, 13)],
            payload=table_payload(),
            **{"agent": "database_discovery"},
        ),
        good(
            "g-db-table-simple",
            "small table",
            claim="customer table.",
            evidence=[ev(SQL, 1, 5)],
            payload={
                "object": "table",
                "name": "customer",
                "columns": ["customer_id", "name", "status"],
                "primary_key": ["customer_id"],
                "declared_foreign_keys": [],
            },
            **{"agent": "database_discovery"},
        ),
        good(
            "g-db-relationship-declared",
            "declared FK",
            evidence=[ev(SQL, 12, 12)],
            payload=relationship(True, "FOREIGN KEY constraint fk_orders_customer"),
            **DB,
        ),
        good(
            "g-db-relationship-inferred",
            "inferred by naming, declared false",
            confidence="Guessing",
            gap="No constraint declared; inferred from the column name.",
            evidence=[ev(SQL, 15, 20)],
            payload={
                **relationship(False, "column name order_id matches orders.order_id"),
                "from_table": "order_line",
                "from_columns": ["order_id"],
                "to_table": "orders",
                "to_columns": ["order_id"],
            },
            **{"agent": "database_discovery", "claim": "order_line probably references orders."},
        ),
        good(
            "g-integration-active",
            "active integration",
            evidence=[ev(PROPS, 2, 3)],
            agent="integration",
            claim="Outbound payment gateway over https.",
            payload=integ,
        ),
        good(
            "g-integration-commented-out",
            "commented-out integration",
            evidence=[ev(PROPS, 4, 4)],
            agent="integration",
            claim="An SMTP host is configured but commented out.",
            payload={
                **integ,
                "system": "smtp",
                "protocol": "smtp",
                "data_exchanged": "notifications",
                "state": "commented_out",
            },
        ),
        good(
            "g-architecture-detected",
            "detected component",
            agent="architecture",
            claim="OrderService holds order logic.",
            payload=arch,
        ),
        good(
            "g-architecture-pattern-with-basis",
            "pattern named with a basis",
            agent="architecture",
            kind="inference",
            confidence="Likely",
            claim="OrderService acts as a service layer.",
            evidence=[ev(JAVA, 5, 5), ev(JAVA, 11, 14)],
            payload={
                **arch,
                "pattern": "service layer",
                "pattern_basis": "class name and method signatures",
            },
        ),
        good(
            "g-architecture-assumed",
            "assumed component",
            agent="architecture",
            confidence="Guessing",
            gap="Layering is not documented.",
            payload={**arch, "origin": "assumed"},
            kind="inference",
            claim="Order logic is the service tier.",
        ),
        good(
            "g-full-kt",
            "full KT section",
            agent="full_kt",
            kind="inference",
            confidence="Guessing",
            gap="Summary of other agents' findings, not read from code.",
            claim="Orders can be cancelled until shipped.",
            payload={"section": "flows", "references": ["BR-R-0001"]},
        ),
    ]


def render(rows: list[dict[str, Any]]) -> str:
    return "".join(json.dumps(row, sort_keys=True, ensure_ascii=False) + "\n" for row in rows)


def main() -> int:
    DATASETS.mkdir(parents=True, exist_ok=True)
    (DATASETS / "bad_findings.jsonl").write_text(render(bad_rows()), encoding="utf-8", newline="\n")
    (DATASETS / "good_findings.jsonl").write_text(
        render(good_rows()), encoding="utf-8", newline="\n"
    )
    print(f"wrote {len(bad_rows())} bad and {len(good_rows())} good rows")
    return 0


if __name__ == "__main__":
    sys.exit(main())
