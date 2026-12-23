"""AGENTS.md section 8: finding, evidence and review are append-only in application code, and
nothing but `findings/store.py` inserts a finding (section 1, rule 2)."""

import ast
from pathlib import Path

import pytest

ROOT = Path(__file__).parents[2]
FINDINGS_CODE = ["services/api/findings/store.py", "services/mcp/findings_store.py"]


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
