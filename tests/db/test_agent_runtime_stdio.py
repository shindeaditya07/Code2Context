"""End to end: the agent loop drives the real findings-store server over stdio (build-plan 3.5).

The model is scripted, so no live call is made. This proves the pieces fit: hidden arguments are
injected, a rejected finding is returned to the model, a corrected one is stored, and the review
and status tools do not exist.
"""

import json
from typing import Any

import pytest

from services.api.agents.runtime import AgentConfig, run_agent
from services.api.agents.toolbox import open_toolbox
from services.api.llm.fake import FakeLLMClient
from services.api.llm.types import PromptRef, ToolResultMessage
from tests.agents.fakes import calls
from tests.aio import sync

from .mcp_fixture import Seeded, seeded  # noqa: F401  (fixture)
from .test_findings_store_stdio import params
from .test_findings_store_tools import finding

ALLOW = ["create_finding", "list_findings", "get_finding"]
CONFIG = AgentConfig(
    "business_rules",
    "0.0.1",
    "system",
    PromptRef(agent="business_rules", version="0.0.1", hash="h"),
    6,
)


@sync
async def test_agent_stores_a_finding_after_correcting_a_rejected_one(seeded: Seeded) -> None:  # noqa: F811
    hidden = {"snapshot_id": seeded.snapshot_id, "agent_run_id": seeded.agent_run_id}
    bad = finding(confidence="Certain", evidence=[])  # V1
    model = FakeLLMClient(
        [
            calls(("create_finding", {"finding": bad})),
            calls(("create_finding", {"finding": finding(), "snapshot_id": "forged"})),
            calls(("get_finding", {"id": "BR-R-0001"})),
            calls(("finish", {})),
        ]
    )
    async with open_toolbox(
        {"findings_store": params(seeded)}, allowlist=ALLOW, hidden_values=hidden
    ) as box:
        for spec in box.specs():
            assert not {"snapshot_id", "agent_run_id"} & set(spec.parameters["properties"])
        outcome = await run_agent(model, box, CONFIG, "Find the rules.")
    assert outcome.status == "finished" and outcome.events == []
    sent: list[Any] = [
        r.content
        for m in model.chat_requests[-1]["messages"]
        if isinstance(m, ToolResultMessage)
        for r in m.results
    ]
    assert 'status="error"' in sent[0] and "E_RULE_VIOLATION:V1" in sent[0]
    stored = json.loads(sent[1].split("\n")[1].replace("&quot;", '"'))
    assert stored["id"] == "BR-R-0001"  # stored under the real snapshot, not the forged one
    assert "BR-R-0001" in sent[2]


@sync
async def test_there_is_no_review_or_status_tool_to_allowlist(seeded: Seeded) -> None:  # noqa: F811
    hidden = {"snapshot_id": seeded.snapshot_id, "agent_run_id": seeded.agent_run_id}
    with pytest.raises(ExceptionGroup) as raised:  # the stdio task group wraps the error
        async with open_toolbox(
            {"findings_store": params(seeded)},
            allowlist=[*ALLOW, "review_finding"],
            hidden_values=hidden,
        ):
            pytest.fail("an agent must not be able to get a review tool")
    assert "not found on any server" in repr(raised.value)
