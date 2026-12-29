"""The live evaluation pipeline end to end with a scripted model (build-plan 3.7): index a tiny
reference system, run the agent twice over the real MCP servers, score, write, clean up.

No live model call is made. This proves the harness, not the agent's quality."""

import json
import os
import sys
import uuid
from datetime import date
from decimal import Decimal
from pathlib import Path
from typing import Any

import pytest
from mcp import StdioServerParameters
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import create_async_engine
from sqlalchemy.pool import NullPool

from evals.agent_eval.live import (
    CostCeilingClient,
    CostCeilingError,
    EvalSetup,
    run_evaluation,
)
from evals.agent_eval.models import EvidenceRef, RunFinding
from evals.agent_eval.report import (
    load_accept_labels,
    load_ground_truth,
    load_match_labels,
    rescore,
)
from services.api.agents.business_rules import agent_version
from services.api.db import schema as t
from services.api.findings.evidence import hash_range
from services.api.indexing import LLMEmbedder
from services.api.llm.errors import TransientProviderError
from services.api.llm.fake import FakeLLMClient
from services.api.llm.recording import InMemoryRecorder
from services.api.llm.types import ChatResult
from services.api.settings import Settings
from tests.agents.fakes import calls, say
from tests.aio import sync
from tests.ingest.conftest import write

from .mcp_fixture import JAVA
from .test_findings_store_tools import RULE, finding

HERE = Path(__file__).parent
SERVE = {
    "code_index": "serve_code_index.py",
    "schema": "serve_schema.py",
    "findings_store": "serve_findings_store.py",
}
PATH = "src/main/java/demo/OrderService.java"
RESULT = json.dumps({"summary": "Read the service.", "not_examined": []})
NAME = "Aditya Shinde"


def servers(store_root: Path) -> dict[str, StdioServerParameters]:
    env = {
        **{k: v for k, v in os.environ.items() if k in {"PATH", "HOME", "SYSTEMROOT"}},
        "DATABASE_URL": os.environ["TEST_DATABASE_URL"],
        "SNAPSHOT_STORE_PATH": str(store_root),
        "PYTHONPATH": str(HERE.parents[1]),
    }
    return {
        name: StdioServerParameters(command=sys.executable, args=[str(HERE / script)], env=env)
        for name, script in SERVE.items()
    }


def one_run() -> list[ChatResult | Exception]:
    good = finding(
        agent_version=agent_version(),
        evidence=[
            {
                "file": PATH,
                "start_line": 9,
                "end_line": 13,
                "content_hash": hash_range(JAVA, 9, 13),
            }
        ],
        payload=RULE,
    )
    return [calls(("create_finding", {"finding": good})), calls(("finish", {})), say(RESULT)]


def write_labels(labels_dir: Path) -> None:
    ref = EvidenceRef(file=PATH, start_line=9, end_line=13, content_hash=hash_range(JAVA, 9, 13))
    key = RunFinding(
        id="BR-R-0001",
        kind="code_fact",
        claim=finding()["claim"],
        confidence="Certain",
        payload=RULE,
        evidence=[ref],
    ).key
    who = {"labelled_by": NAME, "labelled_on": "2026-12-23"}
    (labels_dir / "findings.jsonl").write_text(
        json.dumps({"finding_key": key, "accepted": True, **who}) + "\n", encoding="utf-8"
    )
    (labels_dir / "matches.jsonl").write_text(
        json.dumps({"gt_id": "GT-0001", "finding_key": key, "confirmed": True, **who}) + "\n",
        encoding="utf-8",
    )


def setup(tmp_path: Path, labels: bool = False, runs: int = 2) -> EvalSetup:
    refsys = tmp_path / "refsys"
    write(refsys, PATH, JAVA)
    truth = tmp_path / "ground_truth.jsonl"
    row = {
        "id": "GT-0001", "kind": "validation", "title": "Shipped orders cannot be cancelled",
        "condition": "order is shipped", "action": "reject", "outcome": "exception",
        "evidence": [{"file": PATH, "start_line": 9, "end_line": 13}], "labelled_by": NAME,
    }  # fmt: skip
    truth.write_text(json.dumps(row) + "\n", encoding="utf-8")
    labels_dir = tmp_path / "labels"
    labels_dir.mkdir()
    if labels:
        write_labels(labels_dir)
    return EvalSetup(
        system="tiny", refsys=refsys, runs=runs, max_turns=8, out_root=tmp_path / "results",
        labels_dir=labels_dir, ground_truth=truth, run_id="abc12345", today=date(2026, 12, 23),
    )  # fmt: skip


def settings() -> Settings:
    return Settings(_env_file=None, database_url=os.environ["TEST_DATABASE_URL"], llm_model="fake")


def embedder() -> LLMEmbedder:
    return LLMEmbedder(FakeLLMClient(embed_dimensions=768), model="fake", dimensions=768)


async def left_behind() -> int:
    engine = create_async_engine(os.environ["TEST_DATABASE_URL"], poolclass=NullPool)
    try:
        async with engine.connect() as conn:
            return int(
                (await conn.execute(select(func.count()).select_from(t.snapshot))).scalar_one()
            )
    finally:
        await engine.dispose()


@sync
@pytest.mark.usefixtures("migrated")
async def test_two_runs_are_scored_written_and_cleaned_up(tmp_path: Path) -> None:
    before = await left_behind()
    cfg = setup(tmp_path, labels=True)
    report = await run_evaluation(
        cfg, client=FakeLLMClient([*one_run(), *one_run()]), embedder=embedder(),
        settings=settings(), cost=lambda: Decimal(0), servers=servers,
    )  # fmt: skip
    assert report["invalid"] is False and report["runs"] == 2
    assert report["findings_per_run"] == [1, 1]  # run two matched run one's finding (same ID)
    assert report["precision"]["mean"] == 1.0 and report["precision"]["unlabelled_findings"] == 0
    assert report["recall"]["mean"] == 1.0 and report["recall"]["ground_truth"] == 1
    assert report["evidence_validity"]["value"] == 1.0
    assert report["id_stability"][0]["successes"] == 1 and report["id_stability"][0]["total"] == 1
    assert report["status_per_run"] == ["finished", "finished"]
    out = cfg.out_root / "2026-12-23-abc12345" / f"business_rules-{agent_version()}.json"
    assert json.loads(out.read_text(encoding="utf-8"))["agent_version"] == agent_version()
    assert not (out.parent / "worksheet.jsonl").exists()  # nothing left for a human to label
    assert await left_behind() == before  # the index and findings are deleted afterwards


@sync
@pytest.mark.usefixtures("migrated")
async def test_without_labels_nothing_is_counted_and_a_worksheet_is_written(tmp_path: Path) -> None:
    cfg = setup(tmp_path, runs=1)
    report = await run_evaluation(
        cfg, client=FakeLLMClient(one_run()), embedder=embedder(),
        settings=settings(), cost=lambda: Decimal(0), servers=servers,
    )  # fmt: skip
    assert report["precision"]["unlabelled_findings"] == 1 and report["precision"]["mean"] is None
    assert report["recall"]["mean"] == 0.0  # a proposal is not a confirmed match
    assert report["unreviewed_match_proposals"] == 1
    # Why the run found what it found: turns, and how each tool call ended. No source text.
    (diag,) = report["diagnostics"]
    assert diag["status"] == "finished" and diag["turns"] >= 1
    assert diag["tool_calls"]["create_finding"]["ok"] == 1
    assert diag["final_result"]["summary_chars"] > 0
    rows = [
        json.loads(line)
        for line in (cfg.out_root / "2026-12-23-abc12345" / "worksheet.jsonl")
        .read_text(encoding="utf-8")
        .splitlines()
    ]
    assert [r["file"] for r in rows] == ["findings.jsonl", "matches.jsonl"]
    assert all(r["labelled_by"] == "" for r in rows)
    # Labels written afterwards are scored from the saved runs, with no model call.
    write_labels(cfg.labels_dir)
    saved = cfg.out_root / "2026-12-23-abc12345"
    scored = rescore(
        saved,
        load_ground_truth(cfg.ground_truth),
        load_accept_labels(cfg.labels_dir / "findings.jsonl"),
        load_match_labels(cfg.labels_dir / "matches.jsonl"),
    )
    assert scored["precision"]["mean"] == 1.0 and scored["recall"]["mean"] == 1.0
    assert scored["evidence_validity"]["value"] == 1.0
    assert scored["diagnostics"] == report["diagnostics"]  # kept by a rescore
    assert not (saved / "worksheet.jsonl").exists()  # nothing left to label


@sync
@pytest.mark.usefixtures("migrated")
async def test_a_provider_failure_makes_the_evaluation_invalid_and_three_in_a_row_stop_it(
    tmp_path: Path,
) -> None:
    errors = [TransientProviderError("down", status=503)] * 3
    cfg = setup(tmp_path, runs=5)
    report = await run_evaluation(
        cfg, client=FakeLLMClient(errors), embedder=embedder(), settings=settings(),
        cost=lambda: Decimal(0), servers=servers,
    )  # fmt: skip
    assert report["invalid"] is True and "precision" not in report
    assert report["provider_failures"] == 3 and "in a row" in report["invalid_reason"]
    assert "TransientProviderError: down" in report["invalid_reason"]  # the cause is reported


class StopsAfterFirstTurn:
    """The cost ceiling trips on the second chat call, after one tool call has been made."""

    def __init__(self, inner: FakeLLMClient) -> None:
        self._inner, self._calls = inner, 0
        self.embed = inner.embed

    async def chat(self, *args: Any, **kwargs: Any) -> ChatResult:
        self._calls += 1
        if self._calls > 1:
            raise CostCeilingError("spent INR 21 over the limit INR 20")
        return await self._inner.chat(*args, **kwargs)


@sync
@pytest.mark.usefixtures("migrated")
async def test_a_run_cut_by_the_cost_ceiling_still_reports_what_it_did(tmp_path: Path) -> None:
    cfg = setup(tmp_path, runs=1)
    report = await run_evaluation(
        cfg, client=StopsAfterFirstTurn(FakeLLMClient(one_run())), embedder=embedder(),
        settings=settings(), cost=lambda: Decimal(0), servers=servers,
    )  # fmt: skip
    assert report["invalid"] is True and "over the limit" in report["invalid_reason"]
    (diag,) = report["diagnostics"]
    assert diag["status"] == "stopped_cost"
    assert diag["tool_calls"]["create_finding"]["ok"] == 1


@sync
@pytest.mark.usefixtures("migrated")
async def test_a_single_provider_failure_names_its_cause(tmp_path: Path) -> None:
    cfg = setup(tmp_path, runs=1)
    report = await run_evaluation(
        cfg, client=FakeLLMClient([TransientProviderError("call timed out")]),
        embedder=embedder(), settings=settings(), cost=lambda: Decimal(0), servers=servers,
    )  # fmt: skip
    assert report["invalid"] is True
    assert "TransientProviderError: call timed out" in report["invalid_reason"]
    assert [d["status"] for d in report["diagnostics"]] == ["provider_failure"]


@sync
async def test_the_cost_ceiling_refuses_the_next_call_once_spend_is_over() -> None:
    from services.api.llm.types import UserMessage  # noqa: PLC0415

    recorder = InMemoryRecorder()
    client = CostCeilingClient(FakeLLMClient([say("a"), say("b")]), recorder, Decimal("1"))
    await client.chat([UserMessage(text="x")], system="s")  # nothing spent yet: allowed
    from tests.llm.test_llm import RUN, PROJECT  # noqa: PLC0415,I001
    from services.api.llm.recording import CallRecord  # noqa: PLC0415
    from datetime import UTC, datetime  # noqa: PLC0415

    await recorder.record(
        CallRecord(
            model_call_id=uuid.uuid4(), project_id=PROJECT, agent_run_id=RUN, operation="chat",
            model="m", prompt_version=None, prompt_hash=None, temperature=None, input_tokens=1,
            output_tokens=1, latency_ms=1, cost_inr=Decimal("1.5"), error_class=None,
            created_at=datetime.now(UTC),
        )
    )  # fmt: skip
    with pytest.raises(CostCeilingError):
        await client.chat([UserMessage(text="x")], system="s")
