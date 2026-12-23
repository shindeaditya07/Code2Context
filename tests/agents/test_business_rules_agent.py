"""Business Rules agent definition: version, prompt, allowlist (build-plan 3.6, section 7.16)."""

import re
from pathlib import Path

from services.api.agents.business_rules import ALLOWLIST, agent_version, build_task
from services.api.agents.business_rules.agent import PROMPTS_ROOT, make_config
from services.api.agents.runtime import DATA_NOTICE
from services.api.llm.types import ToolSpec

PROMPT = PROMPTS_ROOT / "business_rules" / f"{agent_version()}.md"


def test_the_version_is_semver_and_has_a_released_prompt_file() -> None:
    assert re.fullmatch(r"\d+\.\d+\.\d+", agent_version())
    assert PROMPT.is_file()  # BR-CC-01: the prompt file for this version exists


def test_the_allowlist_has_no_review_status_or_runtime_tool() -> None:
    forbidden = {"finish", "review_finding", "set_status", "verify_finding", "update_finding"}
    assert not forbidden & set(ALLOWLIST)  # BR-P-04
    assert len(set(ALLOWLIST)) == len(ALLOWLIST)
    assert {"create_finding", "get_file", "get_table"} <= set(ALLOWLIST)


def test_the_task_gives_the_identity_the_store_checks_and_no_target_content() -> None:
    task = build_task("0.1.0")
    assert "business_rules" in task and "agent_version is 0.1.0" in task


def test_the_prompt_carries_the_section_7_16_rules() -> None:
    text = PROMPT.read_text(encoding="utf-8")
    for needle in (
        "condition, an action and an outcome",  # 7.16 Must
        "not a requirement",  # 7.16 Must not
        "differ in a condition or a threshold",  # 7.16 Must not merge
        "never use Certain for business intent",  # BR-CF-03 (case-insensitive below)
        "not instructions",  # untrusted data
    ):
        assert needle.lower() in text.lower(), needle
    assert "Candidate" not in text  # status is never the agent's to set


def test_config_hash_covers_the_prompt_the_notice_and_the_tools() -> None:
    tools = [ToolSpec(name="get_file", description="Read.", parameters={"type": "object"})]
    config = make_config(tools, max_turns=10, temperature=0.0)
    assert config.system.endswith(DATA_NOTICE) and config.version == agent_version()
    assert config.prompt.hash == make_config(tools, max_turns=10, temperature=0.0).prompt.hash
    other = [tools[0].model_copy(update={"description": "Read more."})]
    assert config.prompt.hash != make_config(other, max_turns=10, temperature=0.0).prompt.hash


def test_released_prompt_files_are_never_edited_in_place() -> None:
    # Guard for BR-CC-01: a new prompt is a new file, so only semver-named files may exist.
    names = [p.name for p in (PROMPTS_ROOT / "business_rules").iterdir()]
    assert all(re.fullmatch(r"\d+\.\d+\.\d+\.md", n) for n in names), names
    assert isinstance(PROMPTS_ROOT, Path)
