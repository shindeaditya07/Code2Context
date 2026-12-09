"""Fail on cited rule IDs that do not exist, and on enforced rules with no tagged test."""

import sys

from rules_common import (
    ENFORCED_FILE,
    ROOT,
    RULE_ID,
    RULES_FILE,
    defined_rule_ids,
    tagged_rule_ids,
    tracked_files,
)

SCANNED_SUFFIXES = {".py", ".md", ".ts", ".tsx", ".yml", ".yaml", ".toml", ".jsonl"}


def main() -> int:
    defined = defined_rule_ids()
    files = tracked_files()
    problems: list[str] = []

    for path in files:
        if path == RULES_FILE or path.suffix not in SCANNED_SUFFIXES or not path.is_file():
            continue
        if path.name == "check_rule_ids.py":
            continue
        for lineno, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
            for rule in RULE_ID.findall(line):
                if rule not in defined:
                    problems.append(f"{path.relative_to(ROOT)}:{lineno}: unknown rule {rule}")

    if not ENFORCED_FILE.exists():
        print("FAIL: .rules_enforced is missing")  # fail closed
        return 1
    enforced = [
        ln.split("#")[0].strip()
        for ln in ENFORCED_FILE.read_text(encoding="utf-8").splitlines()
        if ln.split("#")[0].strip()
    ]
    tagged = tagged_rule_ids([p for p in files if p.suffix == ".py" and "tests" in p.parts])
    for rule in enforced:
        if rule not in defined:
            problems.append(f".rules_enforced: unknown rule {rule}")
        elif rule not in tagged:
            problems.append(f".rules_enforced: {rule} has no test tagged @pytest.mark.rule")

    for p in problems:
        print("FAIL:", p)
    if not problems:
        print(f"ok: {len(defined)} rules defined, {len(enforced)} enforced, all tagged")
    return 1 if problems else 0


if __name__ == "__main__":
    sys.exit(main())
