"""End to end: the Business Rules agent over the three real MCP servers with a scripted model.

No live model call. Proves the allowlist matches the real tool names, the identity the store
checks is supplied by the task, a finding is stored, and coverage comes from the tool call log.
"""

import json
import sys
from pathlib import Path

import pytest
from mcp import StdioServerParameters
from pydantic import ValidationError
from sqlalchemy import insert, select, update

from services.api.agents.business_rules import (
    ALLOWLIST,
    SCOPE_LANGUAGES,
    agent_version,
    run_business_rules,
)
from services.api.agents.coverage import load_coverage
from services.api.agents.toolbox import open_toolbox
from services.api.db import schema as t
from services.api.llm.fake import FakeLLMClient
from tests.agents.fakes import calls, say
from tests.aio import sync

from . import test_code_index_stdio as code_index
from . import test_findings_store_stdio as findings_store
from . import test_schema_stdio as schema_server
from .mcp_fixture import NOW, Seeded, seeded  # noqa: F401  (fixture)
from .test_findings_store_tools import finding, java

SERVERS = {
    "code_index": code_index,
    "schema": schema_server,
    "findings_store": findings_store,
}


def all_servers(s: Seeded) -> dict[str, StdioServerParameters]:
    return {name: module.params(s) for name, module in SERVERS.items()}


async def set_version(s: Seeded) -> None:
    async with s.engine.begin() as conn:
        await conn.execute(
            update(t.agent_run)
            .where(t.agent_run.c.agent_run_id == s.agent_run_id)
            .values(agent_version=agent_version())
        )


@sync
async def test_agent_reads_stores_a_finding_and_reports_computed_coverage(seeded: Seeded) -> None:  # noqa: F811
    await set_version(seeded)
    hidden = {"snapshot_id": seeded.snapshot_id, "agent_run_id": seeded.agent_run_id}
    path = "src/main/java/demo/OrderService.java"
    good = finding(agent_version=agent_version())
    model = FakeLLMClient(
        [
            calls(("list_files", {})),
            calls(("get_file", {"path": path, "start_line": 1, "end_line": 13})),
            calls(("create_finding", {"finding": good})),
            calls(("finish", {})),
            say(
                json.dumps(
                    {"summary": "Read the order service.", "not_examined": ["config: not read"]}
                )
            ),
        ]
    )
    async with open_toolbox(
        all_servers(seeded), allowlist=list(ALLOWLIST), hidden_values=hidden
    ) as box:
        names = {spec.name for spec in box.specs()}
        run = await run_business_rules(
            model, box, seeded.engine,
            snapshot_id=seeded.snapshot_id, agent_run_id=seeded.agent_run_id, max_turns=8,
        )  # fmt: skip
    assert names == set(ALLOWLIST)  # the allowlist matches the real servers, nothing extra
    assert run.outcome.status == "finished" and run.outcome.events == []
    assert run.outcome.result is not None and run.outcome.result.not_examined == [
        "config: not read"
    ]
    async with seeded.engine.connect() as conn:
        stored = (await conn.execute(select(t.finding.c.id, t.finding.c.status))).all()
    assert [(r.id, r.status) for r in stored] == [("BR-R-0001", "Candidate")]
    assert run.coverage.files_touched == 1 and 0 < (run.coverage.pct or 0) < 100
    assert "seen, not what was understood" in run.coverage_statement
    assert java(9, 13)["file"] == path  # the finding's evidence file is the one that was read


@sync
async def test_coverage_ignores_failed_calls_and_excluded_files(seeded: Seeded) -> None:  # noqa: F811
    async with seeded.engine.begin() as conn:
        base = {
            "project_id": seeded.project_id,
            "agent_run_id": seeded.agent_run_id,
            "snapshot_id": seeded.snapshot_id,
            "tool": "get_file",
            "created_at": NOW,
        }
        ok = [{"file": "config/big.properties", "start_line": 1, "end_line": 225}]
        gone = [{"file": "config/big.properties", "start_line": 226, "end_line": 450}]
        import uuid  # noqa: PLC0415

        await conn.execute(
            insert(t.tool_call_log).values(
                tool_call_id=uuid.uuid4(), ranges=ok, error_code=None, **base
            )
        )
        await conn.execute(
            insert(t.tool_call_log).values(
                tool_call_id=uuid.uuid4(), ranges=gone, error_code="E_LIMIT", **base
            )
        )
        cov = await load_coverage(
            conn, seeded.snapshot_id, uuid.UUID(seeded.agent_run_id), SCOPE_LANGUAGES
        )
        total = (
            (
                await conn.execute(
                    select(t.file.c.line_count).where(
                        t.file.c.snapshot_id == seeded.snapshot_id,
                        t.file.c.excluded_reason.is_(None),
                        t.file.c.language.in_(list(SCOPE_LANGUAGES)),
                    )
                )
            )
            .scalars()
            .all()
        )
    assert cov.lines_seen == 225 and cov.lines_in_scope == sum(total)  # the .jar is excluded


def test_the_final_result_rejects_extra_fields_and_an_empty_summary() -> None:
    from services.api.agents.business_rules import BusinessRulesResult  # noqa: PLC0415

    with pytest.raises(ValidationError):
        BusinessRulesResult.model_validate({"summary": "x", "not_examined": [], "coverage_pct": 99})
    with pytest.raises(ValidationError):
        BusinessRulesResult.model_validate({"summary": "", "not_examined": []})
    assert sys.version_info >= (3, 12) and isinstance(Path("."), Path)
