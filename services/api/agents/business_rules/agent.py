"""Business Rules agent runner (build-plan 3.6, business-rules.md section 7.16).

Tools: `code-index` and `schema` for reading, `create_finding` for writing, and the read-only
findings-store tools. No review tool exists to allowlist (BR-P-04). The agent's version is the
contents of `VERSION`; a change to the prompt, the output schema, a tool description or the model
increments it (BR-CC-01).
"""

from dataclasses import dataclass
from pathlib import Path
from uuid import UUID

from sqlalchemy.ext.asyncio import AsyncEngine

from services.api.agents.coverage import Coverage, coverage_statement, load_coverage
from services.api.agents.runtime import AgentConfig, AgentOutcome, load_agent_config, run_agent
from services.api.agents.toolbox import Toolbox
from services.api.llm.types import LLMClient, ToolSpec

from .schema import BusinessRulesResult

NAME = "business_rules"
ALLOWLIST = (
    "list_files",
    "search_code",
    "get_file",
    "get_symbol",
    "grep_code",
    "list_tables",
    "get_table",
    "list_relationships",
    "list_objects",
    "create_finding",
    "list_findings",
    "get_finding",
)
# Files the agent is expected to read: where rules live. Excluded files never count (BR-IN-03).
SCOPE_LANGUAGES = ("java", "sql", "xml", "properties", "yaml")
PROMPTS_ROOT = Path(__file__).parents[2] / "prompts"


def agent_version() -> str:
    return (Path(__file__).parent / "VERSION").read_text(encoding="utf-8").strip()


def build_task(version: str) -> str:
    """The per-run task. It gives the identity the finding must carry (the store rejects a
    mismatch) and nothing about the target: target content only arrives through tools."""
    return (
        "Extract the business rules of the system you can reach through your tools.\n"
        f"Your agent is {NAME} and your agent_version is {version}. Put exactly these two values "
        "in every finding."
    )


@dataclass
class BusinessRulesRun:
    outcome: AgentOutcome[BusinessRulesResult]
    coverage: Coverage
    coverage_statement: str


def make_config(tools: list[ToolSpec], *, max_turns: int, temperature: float) -> AgentConfig:
    return load_agent_config(
        PROMPTS_ROOT, NAME, agent_version(), tools, max_turns=max_turns, temperature=temperature
    )


async def run_business_rules(
    client: LLMClient,
    toolbox: Toolbox,
    engine: AsyncEngine,
    *,
    snapshot_id: str,
    agent_run_id: str,
    max_turns: int,
    temperature: float = 0.0,
) -> BusinessRulesRun:
    """Run the agent, then compute coverage from the tool call log (spec section 10)."""
    config = make_config(toolbox.specs(), max_turns=max_turns, temperature=temperature)
    outcome = await run_agent(
        client, toolbox, config, build_task(config.version), result_schema=BusinessRulesResult
    )
    async with engine.connect() as conn:
        coverage = await load_coverage(conn, snapshot_id, UUID(agent_run_id), SCOPE_LANGUAGES)
    return BusinessRulesRun(outcome, coverage, coverage_statement(coverage))
