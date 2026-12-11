"""Fetch the reference systems at their pinned commits into evals/refsys/ (never committed).

Usage: uv run python scripts/fetch_reference_systems.py [name ...]

The pinned commit is the snapshot identifier (BR-IN-01, reference-systems.md section 2). The
script fetches that exact commit, then checks that HEAD equals it; any mismatch fails closed.
"""

import json
import re
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
PINS = ROOT / "evals" / "reference_systems.json"
DEST = ROOT / "evals" / "refsys"
SHA = re.compile(r"[0-9a-f]{40}")
NAME = re.compile(r"[a-z0-9][a-z0-9._-]*")


def load_pins(path: Path = PINS) -> list[dict[str, str]]:
    """Read and validate the pin list. A pin must be a full 40-hex commit, never a branch."""
    pins: list[dict[str, str]] = json.loads(path.read_text(encoding="utf-8"))
    for pin in pins:
        if not NAME.fullmatch(pin["name"]):
            raise ValueError(f"unsafe reference system name: {pin['name']!r}")
        if not SHA.fullmatch(pin["commit"]):
            raise ValueError(f"{pin['name']}: commit must be a full 40-character hash")
        if not pin["repository"].startswith("https://"):
            raise ValueError(f"{pin['name']}: repository must be an https URL")
    return pins


def git(args: list[str], cwd: Path) -> str:
    done = subprocess.run(  # noqa: S603 - fixed argv, no shell
        ["git", *args],  # noqa: S607
        cwd=cwd,
        check=True,
        capture_output=True,
        text=True,
        timeout=900,
    )
    return done.stdout.strip()


def fetch(pin: dict[str, str], dest: Path = DEST) -> str:
    target = dest / pin["name"]
    if not (target / ".git").is_dir():
        target.mkdir(parents=True, exist_ok=True)
        git(["init", "-q"], target)
        git(["remote", "add", "origin", pin["repository"]], target)
    if not _has_head(target) or git(["rev-parse", "HEAD"], target) != pin["commit"]:
        git(["fetch", "-q", "--depth", "1", "origin", pin["commit"]], target)
        git(["checkout", "-q", "--force", "FETCH_HEAD"], target)
    head = git(["rev-parse", "HEAD"], target)
    if head != pin["commit"]:
        raise RuntimeError(f"{pin['name']}: HEAD {head} does not match the pin")
    return head


def _has_head(target: Path) -> bool:
    done = subprocess.run(  # noqa: S603
        ["git", "rev-parse", "-q", "--verify", "HEAD"],  # noqa: S607
        cwd=target,
        capture_output=True,
        check=False,
    )
    return done.returncode == 0


def main(argv: list[str]) -> int:
    pins = load_pins()
    wanted = set(argv) or {p["name"] for p in pins}
    unknown = wanted - {p["name"] for p in pins}
    if unknown:
        print(f"unknown reference system(s): {sorted(unknown)}", file=sys.stderr)
        return 2
    for pin in pins:
        if pin["name"] in wanted:
            head = fetch(pin)
            print(f"{pin['name']}: {head[:10]} ok")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
