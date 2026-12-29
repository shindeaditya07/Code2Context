"""`make eval`: live agent runs on a reference system (build-plan 3.7, spec section 19).

Indexes the checkout into the database, runs the Business Rules agent N times over the real MCP
servers, collects what each run produced, scores it against the labels in `evals/labels/<system>/`
and writes `evals/results/<date>-<run-id>/<agent>-<version>.json` plus a worksheet of what a human
still has to label. It never labels anything itself (AGENTS.md section 10).

Cost and failure rules (AGENTS.md section 10): `--max-cost-inr` is required and the run stops when
spend passes it; a hosted provider with a zero price is refused; a provider failure makes the
evaluation invalid (no metrics are written) and three in a row stop it. The index and findings are
deleted from the database afterwards.
"""

import argparse
import asyncio
import json
import os
import sys
import tempfile
import uuid
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, date, datetime
from decimal import Decimal
from pathlib import Path
from time import monotonic
from typing import Any, cast

from mcp import StdioServerParameters
from sqlalchemy import delete, insert, select, update
from sqlalchemy.ext.asyncio import AsyncEngine, create_async_engine
from sqlalchemy.pool import NullPool

from evals.retrieval import make_embedder
from services.api.agents.business_rules import ALLOWLIST, agent_version, run_business_rules
from services.api.agents.business_rules.agent import make_config
from services.api.agents.toolbox import open_toolbox
from services.api.db import schema as t
from services.api.findings import evidence as ev
from services.api.indexing import Embedder, build_chunks
from services.api.indexing.store import replace_chunks
from services.api.ingest import ingest_snapshot
from services.api.ingest.paths import resolve_inside
from services.api.ingest.store import delete_snapshot, snapshot_dir
from services.api.llm.errors import (
    CircuitOpenError,
    PermanentProviderError,
    StructuredOutputError,
    TransientProviderError,
)
from services.api.llm.factory import build_llm_client, chat_prices, is_local_url
from services.api.llm.recording import InMemoryRecorder
from services.api.llm.types import ChatResult, LLMClient, Message, PromptRef, ToolSpec
from services.api.models.findings import Evidence
from services.api.models.snapshot import Encoding
from services.api.settings import Settings

from .models import EvidenceRef, GroundTruthRule, RunFinding
from .report import (
    RunData,
    build_report,
    load_accept_labels,
    load_ground_truth,
    load_match_labels,
    save_runs,
    worksheet_rows,
    write_report,
)

ROOT = Path(__file__).resolve().parents[2]
SERVER_MODULES = {
    "code_index": "services.mcp.code_index",
    "schema": "services.mcp.schema",
    "findings_store": "services.mcp.findings_store",
}
MAX_CONSECUTIVE_PROVIDER_FAILURES = 3  # spec section 19
PROVIDER_ERRORS = (TransientProviderError, PermanentProviderError, CircuitOpenError)
ServerFactory = Callable[[Path], Mapping[str, StdioServerParameters]]


class CostCeilingError(RuntimeError):
    """Spend passed --max-cost-inr; the evaluation stops (budgets are limits, BR-OR-05)."""


class CostCeilingClient:
    """Refuses the next chat call once recorded spend is over the ceiling."""

    def __init__(self, inner: LLMClient, recorder: InMemoryRecorder, max_inr: Decimal) -> None:
        self._inner, self._recorder, self._max = inner, recorder, max_inr
        self.embed = inner.embed

    def spent(self) -> Decimal:
        return sum((c.cost_inr for c in self._recorder.calls), Decimal(0))

    async def chat(
        self,
        messages: Sequence[Message],
        *,
        system: str,
        tools: Sequence[ToolSpec] = (),
        response_schema: dict[str, Any] | None = None,
        temperature: float = 0.0,
        prompt: PromptRef | None = None,
    ) -> ChatResult:
        if self.spent() > self._max:
            raise CostCeilingError(f"spent INR {self.spent()} over the limit INR {self._max}")
        return await self._inner.chat(
            messages,
            system=system,
            tools=tools,
            response_schema=response_schema,
            temperature=temperature,
            prompt=prompt,
        )


def default_servers(store_root: Path) -> dict[str, StdioServerParameters]:
    """The three servers as stdio children, configured from the environment (Settings)."""
    env = {
        **os.environ,
        "SNAPSHOT_STORE_PATH": str(store_root),
        "PYTHONPATH": str(ROOT),
    }
    return {
        name: StdioServerParameters(command=sys.executable, args=["-m", module], env=env)
        for name, module in SERVER_MODULES.items()
    }


@dataclass(frozen=True)
class EvalSetup:
    system: str
    refsys: Path
    runs: int
    max_turns: int
    out_root: Path
    labels_dir: Path
    ground_truth: Path
    run_id: str
    today: date


async def _findings_of(
    conn: Any, snapshot_id: str
) -> tuple[dict[str, RunFinding], dict[str, set[str]]]:
    """Every finding of the snapshot by id, and for each agent run the ids it produced: findings it
    wrote plus findings it matched (a match writes only an audit row, see store.record_match)."""
    rows = (
        await conn.execute(select(t.finding).where(t.finding.c.snapshot_id == snapshot_id))
    ).all()
    refs: dict[str, list[EvidenceRef]] = {}
    for e in (
        await conn.execute(
            select(t.evidence)
            .where(t.evidence.c.snapshot_id == snapshot_id)
            .order_by(t.evidence.c.finding_id, t.evidence.c.ordinal)
        )
    ).all():
        refs.setdefault(e.finding_id, []).append(
            EvidenceRef(
                file=e.file,
                start_line=e.start_line,
                end_line=e.end_line,
                content_hash=e.content_hash,
            )
        )
    by_id = {
        r.id: RunFinding(
            id=r.id,
            kind=r.kind,
            claim=r.claim,
            confidence=r.confidence,
            payload=r.payload,
            evidence=refs.get(r.id, []),
        )
        for r in rows
    }
    produced: dict[str, set[str]] = {}
    for r in rows:
        produced.setdefault(str(r.agent_run_id), set()).add(r.id)
    audit = (
        await conn.execute(
            select(t.audit_log.c.detail).where(
                t.audit_log.c.snapshot_id == snapshot_id,
                t.audit_log.c.action == "finding_matched",
            )
        )
    ).all()
    for row in audit:
        produced.setdefault(row.detail["agent_run_id"], set()).add(row.detail["finding_id"])
    return by_id, produced


def snapshot_verifier(
    store_root: Path, snapshot_id: str, encodings: Mapping[str, str]
) -> Callable[[EvidenceRef], bool]:
    """Re-checks an evidence reference against the stored snapshot tree (BR-QA-04). Any error is a
    failed check, never a pass."""
    tree = snapshot_dir(store_root, snapshot_id) / "tree"

    def read(path: str) -> str | None:
        if path not in encodings:
            return None
        return ev.decode_source(
            resolve_inside(tree, path).read_bytes(), cast(Encoding, encodings[path])
        )

    def verify(ref: EvidenceRef) -> bool:
        try:
            return ev.verify_ref(Evidence.model_validate(ref.model_dump()), read) == "ok"
        except Exception:  # fail closed: an error is not a pass
            return False

    return verify


async def run_evaluation(
    setup: EvalSetup,
    *,
    client: LLMClient,
    embedder: Embedder,
    settings: Settings,
    cost: Callable[[], Decimal],
    servers: ServerFactory = default_servers,
    clock: Callable[[], datetime] = lambda: datetime.now(UTC),
) -> dict[str, Any]:
    """Index, run the agent `setup.runs` times, score, write. Returns the report."""
    rules = load_ground_truth(setup.ground_truth)
    if not rules:
        raise SystemExit(f"no ground truth at {setup.ground_truth}")
    project = uuid.uuid4()
    engine = create_async_engine(settings.database_url, poolclass=NullPool)
    with tempfile.TemporaryDirectory() as store:
        store_root = Path(store)
        ingested = ingest_snapshot(
            kind="local_path",
            path=setup.refsys,
            project_id=project,
            store_root=store_root,
            clock=clock,
        )
        snap = ingested.snapshot
        try:
            await _seed(engine, project, ingested, embedder, snap.snapshot_id, setup)
            return await _run_all(
                setup,
                engine,
                client,
                settings,
                cost,
                servers,
                store_root,
                project,
                snap,
                rules,
                ingested.files,
            )
        finally:
            async with engine.begin() as conn:
                await conn.execute(
                    delete(t.snapshot).where(t.snapshot.c.snapshot_id == snap.snapshot_id)
                )
            delete_snapshot(store_root, snap.snapshot_id)
            await engine.dispose()


async def _seed(
    engine: AsyncEngine,
    project: uuid.UUID,
    ingested: Any,
    embedder: Embedder,
    snap_id: str,
    setup: EvalSetup,
) -> None:
    snap = ingested.snapshot
    built = await build_chunks(Path(snap.read_only_path), snap_id, ingested.files, embedder)
    async with engine.begin() as conn:
        await conn.execute(
            insert(t.snapshot).values(**{**snap.model_dump(), "created_at": snap.created_at})
        )
        await conn.execute(
            insert(t.file), [{**f.model_dump(), "project_id": project} for f in ingested.files]
        )
        await replace_chunks(conn, project_id=project, snapshot_id=snap_id, chunks=built.chunks)


def _rules_version() -> str:
    return str(json.loads((ROOT / ".rules_lock").read_text(encoding="utf-8"))["version"])


async def run_diagnostics(
    engine: AsyncEngine,
    agent_run: uuid.UUID,
    outcome: Any | None,
    *,
    cost_inr: float,
    cut_by: str = "stopped_cost",
) -> dict[str, Any]:
    """Why a run found what it found: turns, tokens, and which tools the model called and how
    each call ended. Counts and codes only, never source text or model text."""
    async with engine.connect() as conn:
        rows = (
            await conn.execute(
                select(t.tool_call_log.c.tool, t.tool_call_log.c.error_code).where(
                    t.tool_call_log.c.agent_run_id == agent_run
                )
            )
        ).all()
    calls: dict[str, dict[str, Any]] = {}
    for tool, error in rows:
        entry = calls.setdefault(tool, {"ok": 0, "errors": {}})
        if error is None:
            entry["ok"] += 1
        else:
            entry["errors"][error] = entry["errors"].get(error, 0) + 1
    if outcome is None:  # cut short (cost ceiling or provider failure): what it did before that
        return {"status": cut_by, "cost_inr": cost_inr, "tool_calls": calls}
    events: dict[str, int] = {}
    for event in outcome.events:
        key = f"{event.kind}:{event.tool}"
        events[key] = events.get(key, 0) + 1
    result = outcome.result
    return {
        "status": outcome.status,
        "cost_inr": cost_inr,
        "turns": outcome.turns,
        "input_tokens": outcome.usage.input_tokens,
        "output_tokens": outcome.usage.output_tokens,
        "tool_calls": calls,
        "events": events,
        "final_result": None
        if result is None
        else {"summary_chars": len(result.summary), "not_examined": len(result.not_examined)},
    }


async def _run_all(
    setup: EvalSetup,
    engine: AsyncEngine,
    client: LLMClient,
    settings: Settings,
    cost: Callable[[], Decimal],
    servers: ServerFactory,
    store_root: Path,
    project: uuid.UUID,
    snap: Any,
    rules: list[GroundTruthRule],
    files: Sequence[Any],
) -> dict[str, Any]:
    run_id = uuid.uuid4()
    started = datetime.now(UTC)
    async with engine.begin() as conn:
        await conn.execute(
            insert(t.run).values(
                run_id=run_id, project_id=project, snapshot_id=snap.snapshot_id, status="running",
                budget={}, rules_version=_rules_version(), created_at=started,
            )
        )  # fmt: skip
    version = agent_version()
    completed: list[tuple[uuid.UUID, RunData]] = []
    provider_failures = consecutive = 0
    last_cause = ""
    diagnostics: list[dict[str, Any]] = []
    invalid: str | None = None
    stopped: str | None = None
    prompt_hash = ""
    for _ in range(setup.runs):
        agent_run = uuid.uuid4()
        async with engine.begin() as conn:
            await conn.execute(
                insert(t.agent_run).values(
                    agent_run_id=agent_run, run_id=run_id, project_id=project,
                    agent="business_rules", agent_version=version,
                    prompt_hash="sha256:" + "0" * 64, model=settings.llm_model,
                    status="running", cost_inr=0, started_at=datetime.now(UTC),
                )
            )  # fmt: skip
        before, clock_start = cost(), monotonic()
        hidden = {"snapshot_id": snap.snapshot_id, "agent_run_id": str(agent_run)}
        status = "failed"
        coverage_pct: float | None = None
        try:
            async with open_toolbox(
                servers(store_root), allowlist=list(ALLOWLIST), hidden_values=hidden
            ) as box:
                config = make_config(
                    box.specs(), max_turns=setup.max_turns, temperature=settings.llm_temperature
                )
                prompt_hash = config.prompt.hash
                async with engine.begin() as conn:
                    await conn.execute(
                        update(t.agent_run)
                        .where(t.agent_run.c.agent_run_id == agent_run)
                        .values(prompt_hash=prompt_hash)
                    )
                outcome = await run_business_rules(
                    client, box, engine, snapshot_id=snap.snapshot_id, agent_run_id=str(agent_run),
                    max_turns=setup.max_turns, temperature=settings.llm_temperature,
                )  # fmt: skip
            status, coverage_pct = outcome.outcome.status, outcome.coverage.pct
            diagnostics.append(
                await run_diagnostics(
                    engine, agent_run, outcome.outcome, cost_inr=float(cost() - before)
                )
            )
            consecutive = 0
        except CostCeilingError as error:
            stopped = str(error)
            diagnostics.append(
                await run_diagnostics(engine, agent_run, None, cost_inr=float(cost() - before))
            )
        except PROVIDER_ERRORS as error:
            provider_failures += 1
            consecutive += 1
            # Adapter messages are fixed strings or a status code, never prompt or response text.
            invalid = f"provider failure ({type(error).__name__}: {error}): the numbers say nothing"
            diagnostics.append(
                await run_diagnostics(
                    engine,
                    agent_run,
                    None,
                    cost_inr=float(cost() - before),
                    cut_by="provider_failure",
                )
            )
            last_cause = f"{type(error).__name__}: {error}"
        except StructuredOutputError:
            consecutive = 0  # the model's own failure to follow the schema: scored, not invalid
        finally:
            spent = cost() - before
            async with engine.begin() as conn:
                await conn.execute(
                    update(t.agent_run)
                    .where(t.agent_run.c.agent_run_id == agent_run)
                    .values(
                        status="completed" if status in {"finished", "max_turns"} else "failed",
                        cost_inr=spent, ended_at=datetime.now(UTC), coverage_pct=coverage_pct,
                    )
                )  # fmt: skip
        if stopped is not None or consecutive >= MAX_CONSECUTIVE_PROVIDER_FAILURES:
            break
        if status in {"finished", "max_turns", "failed"} and invalid is None:
            completed.append(
                (
                    agent_run,
                    RunData(
                        [], float(spent), (monotonic() - clock_start) / 60, status, coverage_pct
                    ),
                )
            )
    async with engine.connect() as conn:
        by_id, produced = await _findings_of(conn, snap.snapshot_id)
    runs = [
        RunData(
            sorted((by_id[i] for i in produced.get(str(rid), set())), key=lambda f: f.id),
            d.cost_inr, d.minutes, d.status, d.coverage_pct,
        )
        for rid, d in completed
    ]  # fmt: skip
    if consecutive >= MAX_CONSECUTIVE_PROVIDER_FAILURES:
        invalid = (
            f"{MAX_CONSECUTIVE_PROVIDER_FAILURES} provider failures in a row ({last_cause}); "
            "the run was stopped"
        )
    if not runs and invalid is None:
        invalid = stopped or "no agent run completed"
    accept = load_accept_labels(setup.labels_dir / "findings.jsonl")
    matches = load_match_labels(setup.labels_dir / "matches.jsonl")
    encodings = {f.path: f.encoding for f in files if f.encoding}
    report = build_report(
        agent="business_rules", agent_version=version, prompt_hash=prompt_hash,
        model=settings.llm_model, rules_version=_rules_version(), system=setup.system,
        snapshot=snap.snapshot_id, rules=rules, runs=runs, accept_labels=accept, matches=matches,
        verify=snapshot_verifier(store_root, snap.snapshot_id, encodings), invalid_reason=invalid,
    )  # fmt: skip
    if stopped is not None and invalid is None:
        report["stopped"] = stopped  # the cut run is dropped; the others are scored
    report["provider_failures"] = provider_failures
    report["diagnostics"] = diagnostics
    out = setup.out_root / f"{setup.today.isoformat()}-{setup.run_id}"
    write_report(out, report, [] if invalid else worksheet_rows(rules, runs, accept, matches))
    if not invalid:
        verify = snapshot_verifier(store_root, snap.snapshot_id, encodings)
        bad = {ref for r in runs for f in r.findings for ref in f.evidence if not verify(ref)}
        header = {
            k: report[k]
            for k in (
                "agent", "agent_version", "prompt_hash", "model", "rules_version", "system",
                "snapshot", "provider_failures",
            )
        }  # fmt: skip
        for extra in ("stopped", "diagnostics"):
            if extra in report:
                header[extra] = report[extra]
        save_runs(out, header, runs, sorted(bad, key=lambda r: r.model_dump_json()))
    return report


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Live Business Rules agent evaluation.")
    parser.add_argument("--system", default="jpetstore-6")
    parser.add_argument("--refsys", type=Path)
    parser.add_argument("--runs", type=int, default=3)
    parser.add_argument("--max-turns", type=int, default=40)
    parser.add_argument("--max-cost-inr", type=Decimal, required=True)
    parser.add_argument("--out-root", type=Path, default=ROOT / "evals" / "results")
    args = parser.parse_args(argv)
    if args.max_cost_inr <= 0 or args.runs < 1 or args.max_turns < 1:
        print("FAIL: --max-cost-inr, --runs and --max-turns must be greater than 0")
        return 2
    refsys = args.refsys or ROOT / "evals" / "refsys" / args.system
    if not refsys.is_dir():
        print(f"FAIL: {refsys} not found; run make fetch-refsys")
        return 2
    settings = Settings()
    hosted = not (settings.llm_provider == "openai_compat" and is_local_url(settings.llm_base_url))
    if hosted and chat_prices(settings).is_zero:
        print("FAIL: LLM_INPUT_PRICE_INR_PER_1M and LLM_OUTPUT_PRICE_INR_PER_1M are zero; set them")
        return 2
    recorder = InMemoryRecorder()
    inner = build_llm_client(
        settings, recorder=recorder, project_id=uuid.uuid4(), agent_run_id=None
    )
    client = CostCeilingClient(inner, recorder, args.max_cost_inr)
    embedder = make_embedder("configured", settings, args.max_cost_inr)
    setup = EvalSetup(
        system=args.system,
        refsys=refsys,
        runs=args.runs,
        max_turns=args.max_turns,
        out_root=args.out_root,
        labels_dir=ROOT / "evals" / "labels" / args.system,
        ground_truth=ROOT / "evals" / "datasets" / args.system / "ground_truth.jsonl",
        run_id=uuid.uuid4().hex[:8],
        today=datetime.now(UTC).date(),
    )
    report = asyncio.run(
        run_evaluation(
            setup, client=client, embedder=embedder, settings=settings, cost=client.spent
        )
    )
    print(json.dumps(report, indent=2))
    return 1 if report["invalid"] else 0


if __name__ == "__main__":
    sys.exit(main())
