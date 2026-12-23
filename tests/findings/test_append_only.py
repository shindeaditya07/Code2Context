"""AGENTS.md section 8: finding, evidence and review are append-only in application code, and
nothing but `findings/store.py` inserts a finding (section 1, rule 2)."""

import ast
from pathlib import Path

import pytest

ROOT = Path(__file__).parents[2]
FINDINGS_CODE = [
    "services/api/findings/store.py",
    "services/api/findings/review.py",
    "services/mcp/findings_store.py",
]


def calls(path: Path) -> set[str]:
    names: set[str] = set()
    for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
        if isinstance(node, ast.Call):
            func = node.func
            names.add(func.attr if isinstance(func, ast.Attribute) else getattr(func, "id", ""))
    return names


@pytest.mark.parametrize("path", FINDINGS_CODE)
def test_the_findings_code_never_updates_or_deletes(path: str) -> None:
    assert not calls(ROOT / path) & {"update", "delete", "truncate"}


def test_only_the_store_inserts_into_finding_and_evidence() -> None:
    offenders = []
    for path in sorted((ROOT / "services").rglob("*.py")):
        source = path.read_text(encoding="utf-8")
        inserts = "insert(t.finding)" in source or "insert(t.evidence)" in source
        if inserts and path.relative_to(ROOT).as_posix() != "services/api/findings/store.py":
            offenders.append(path.relative_to(ROOT).as_posix())
    assert offenders == []


@pytest.mark.parametrize("folder", ["mcp", "api/agents"])
def test_neither_an_mcp_server_nor_the_agent_runtime_can_reach_the_review_service(
    folder: str,
) -> None:
    """BR-P-04, BR-HR-02: review is not an MCP tool and no agent code imports the review module."""
    for path in sorted((ROOT / "services" / folder).rglob("*.py")):
        source = path.read_text(encoding="utf-8")
        assert "findings.review" not in source and "findings import review" not in source, path
        assert "submit_review" not in source, path


def test_the_review_service_only_inserts_review_and_audit_rows() -> None:
    source = (ROOT / "services/api/findings/review.py").read_text(encoding="utf-8")
    inserts = [line.strip() for line in source.splitlines() if "sa.insert(" in line]
    assert inserts == ["sa.insert(t.review).values(", "sa.insert(t.audit_log).values("]
