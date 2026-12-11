import json
import subprocess
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "scripts"))

import fetch_reference_systems as frs  # noqa: E402

GOOD = {
    "name": "demo",
    "role": "small",
    "repository": "https://example.com/demo.git",
    "commit": "a" * 40,
    "licence": "Apache-2.0",
}


def write(tmp_path: Path, pins: list[dict[str, str]]) -> Path:
    path = tmp_path / "pins.json"
    path.write_text(json.dumps(pins), encoding="utf-8")
    return path


def test_committed_pins_are_valid() -> None:
    pins = frs.load_pins()
    assert {p["role"] for p in pins} == {"small", "large"}


@pytest.mark.parametrize(
    "bad",
    [
        {"commit": "main"},
        {"commit": "abc123"},
        {"name": "../evil"},
        {"repository": "file:///tmp/x"},
    ],
)
def test_bad_pins_are_refused(tmp_path: Path, bad: dict[str, str]) -> None:
    with pytest.raises(ValueError):
        frs.load_pins(write(tmp_path, [{**GOOD, **bad}]))


def run(args: list[str], cwd: Path) -> str:
    done = subprocess.run(  # noqa: S603 - test helper, fixed argv
        ["git", *args],  # noqa: S607
        cwd=cwd,
        check=True,
        capture_output=True,
        text=True,
    )
    return done.stdout.strip()


def test_fetch_pins_the_commit_and_is_repeatable(tmp_path: Path) -> None:
    origin = tmp_path / "origin"
    origin.mkdir()
    run(["init", "-q"], origin)
    run(["config", "user.email", "t@example.com"], origin)
    run(["config", "user.name", "t"], origin)
    (origin / "a.txt").write_text("one", encoding="utf-8")
    run(["add", "."], origin)
    run(["commit", "-q", "-m", "one"], origin)
    pinned = run(["rev-parse", "HEAD"], origin)
    (origin / "a.txt").write_text("two", encoding="utf-8")
    run(["commit", "-q", "-am", "two"], origin)

    pin = {**GOOD, "repository": str(origin), "commit": pinned}
    dest = tmp_path / "refsys"
    assert frs.fetch(pin, dest) == pinned
    assert frs.fetch(pin, dest) == pinned  # second run changes nothing
    assert (dest / "demo" / "a.txt").read_text(encoding="utf-8") == "one"


def test_unknown_name_is_refused() -> None:
    assert frs.main(["no-such-system"]) == 2
