"""Shared helpers for the business-rules checks (spec.md section 15)."""

import ast
import hashlib
import json
import re
import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
RULES_FILE = ROOT / "docs" / "business-rules.md"
LOCK_FILE = ROOT / ".rules_lock"
ENFORCED_FILE = ROOT / ".rules_enforced"

# Rule IDs have exactly two digits. Finding IDs (BR-R-0001) have four or more, so they never match.
RULE_ID = re.compile(r"(?<![\w-])BR-[A-Z]{1,3}-\d{2}(?!\d)")
VERSION = re.compile(r"\*\*Document status:\*\*\s*(.+)")


def rules_sha256(path: Path = RULES_FILE) -> str:
    """SHA-256 of the file with CRLF normalised, so Windows and Linux agree."""
    data = path.read_bytes().replace(b"\r\n", b"\n")
    return hashlib.sha256(data).hexdigest()


def rules_version(path: Path = RULES_FILE) -> str:
    match = VERSION.search(path.read_text(encoding="utf-8"))
    if not match:
        raise ValueError("business-rules.md has no 'Document status' version header")
    return match.group(1).strip()


def read_lock() -> dict[str, str]:
    data = json.loads(LOCK_FILE.read_text(encoding="utf-8"))
    return {"version": str(data["version"]), "sha256": str(data["sha256"])}


def defined_rule_ids(path: Path = RULES_FILE) -> set[str]:
    """Rule IDs defined as bold list items: '- **BR-CC-01** ...' or '- **BR-P-01 Title.** ...'."""
    text = path.read_text(encoding="utf-8")
    return set(re.findall(r"\*\*(BR-[A-Z]{1,3}-\d{2})[\s*]", text))


def tracked_files() -> list[Path]:
    out = subprocess.run(  # noqa: S603
        ["git", "ls-files", "-z", "--cached", "--others", "--exclude-standard"],  # noqa: S607
        cwd=ROOT,
        capture_output=True,
        check=True,
    ).stdout.decode()
    return [ROOT / p for p in out.split("\0") if p]


def tagged_rule_ids(test_files: list[Path]) -> set[str]:
    """Rule IDs declared by @pytest.mark.rule("...") anywhere in the given test files."""
    found: set[str] = set()
    for path in test_files:
        tree = ast.parse(path.read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            if (
                isinstance(node, ast.Call)
                and isinstance(node.func, ast.Attribute)
                and node.func.attr == "rule"
            ):
                found.update(
                    a.value
                    for a in node.args
                    if isinstance(a, ast.Constant) and isinstance(a.value, str)
                )
    return found
