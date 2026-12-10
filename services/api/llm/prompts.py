"""Versioned prompt files and the prompt hash (AGENTS.md section 5, BR-CC-01).

Layout: <root>/<agent>/<semver>.md. The hash covers the prompt text and the tool descriptions, so
changing either is a new agent version. Released prompt files are immutable: a change is a new file.
"""

import hashlib
import json
import re
from collections.abc import Sequence
from pathlib import Path

from .types import PromptRef, ToolSpec

_SEMVER = re.compile(r"^\d+\.\d+\.\d+$")
_AGENT = re.compile(r"^[a-z_]+$")


def hash_prompt(text: str, tools: Sequence[ToolSpec] = ()) -> str:
    canonical = json.dumps(
        {
            "prompt": text.replace("\r\n", "\n"),
            "tools": sorted((t.model_dump() for t in tools), key=lambda t: str(t["name"])),
        },
        sort_keys=True,
        separators=(",", ":"),
    )
    return "sha256:" + hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def load_prompt(
    root: Path, agent: str, version: str, tools: Sequence[ToolSpec] = ()
) -> tuple[str, PromptRef]:
    """Read prompts/<agent>/<version>.md and return its text with a PromptRef."""
    if not _AGENT.fullmatch(agent) or not _SEMVER.fullmatch(version):
        raise ValueError("agent must be snake_case and version must be semver")
    text = (root / agent / f"{version}.md").read_text(encoding="utf-8")
    return text, PromptRef(agent=agent, version=version, hash=hash_prompt(text, tools))
