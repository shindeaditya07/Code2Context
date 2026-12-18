"""`make eval-retrieval` (build-plan 2.6, spec sections 12 and 19): hit@k of hybrid search.

For each hand-written question the expected answer is one or more line ranges. A question is a hit
when any of the top k chunks overlaps an expected range in the same file. The rate is printed with a
Wilson interval; with 20 questions one miss moves it by 5 points (reference-systems.md section 5).

Two embedders:
- `fake` is a hashed vector with no meaning. It checks wiring, and its hit rate is effectively the
  keyword half of search alone. It is never the retrieval figure (spec section 12).
- `configured` is the embedding model in Settings (local OpenAI-compatible server or Gemini). A
  hosted provider needs `--max-cost-inr` and a non-zero price; the run stops when spend passes it.

Everything runs in one database transaction that is rolled back, so the index of the reference
system is never kept. The reference system is read from its checkout (`make fetch-refsys`) and is
never written (BR-P-05). Labels are written or adopted by a human (AGENTS.md section 10).
"""

import argparse
import asyncio
import json
import sys
import tempfile
import uuid
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from decimal import Decimal
from pathlib import Path
from typing import Any

from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import insert
from sqlalchemy.ext.asyncio import create_async_engine
from sqlalchemy.pool import NullPool

from evals.stats import wilson_interval
from services.api.db import schema as t
from services.api.indexing import Embedder, LLMEmbedder, SearchHit, build_chunks, hybrid_search
from services.api.indexing.store import replace_chunks
from services.api.ingest import ingest_snapshot
from services.api.llm.factory import build_llm_client, embed_prices, is_local_url
from services.api.llm.fake import FakeLLMClient
from services.api.llm.recording import InMemoryRecorder
from services.api.settings import Settings

ROOT = Path(__file__).resolve().parent.parent
DATASET_DIR = ROOT / "evals" / "datasets" / "retrieval"
TARGET = 0.80  # spec section 19
DIMENSIONS = 768


class Span(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)
    file: str
    start_line: int = Field(ge=1)
    end_line: int = Field(ge=1)


class Question(BaseModel):
    """One labelled question. `labelled_by` stays empty until a human adopts the row."""

    model_config = ConfigDict(extra="forbid", frozen=True)
    id: str
    system: str
    snapshot: str
    question: str
    expected: list[Span] = Field(min_length=1)
    labelled_by: str
    labelled_on: str
    notes: str = ""


@dataclass(frozen=True)
class Outcome:
    question: Question
    rank: int | None  # 1-based rank of the first overlapping chunk within k, else None
    top: tuple[str, ...] = ()  # file:start-end of the returned chunks, to see why a miss missed


def load_questions(path: Path) -> list[Question]:
    return [
        Question.model_validate_json(line)
        for line in path.read_text(encoding="utf-8").splitlines()
        if line
    ]


def overlaps(hit: SearchHit, span: Span) -> bool:
    return (
        hit.file_path == span.file
        and hit.start_line <= span.end_line
        and span.start_line <= hit.end_line
    )


def first_hit_rank(hits: Sequence[SearchHit], expected: Sequence[Span], k: int) -> int | None:
    for rank, hit in enumerate(hits[:k], start=1):
        if any(overlaps(hit, span) for span in expected):
            return rank
    return None


def summarise(outcomes: Sequence[Outcome]) -> dict[str, Any]:
    total = len(outcomes)
    hits = sum(1 for o in outcomes if o.rank is not None)
    low, high = wilson_interval(hits, total)
    return {
        "hits": hits,
        "total": total,
        "hit_rate": hits / total if total else 0.0,
        "wilson_95": [round(low, 3), round(high, 3)],
        "misses": [o.question.id for o in outcomes if o.rank is None],
    }


class BudgetExceeded(RuntimeError):
    pass


class _Budgeted:
    """Stops an embedding run when recorded spend passes the ceiling."""

    def __init__(self, inner: Embedder, recorder: InMemoryRecorder, max_inr: Decimal) -> None:
        self._inner, self._recorder, self._max = inner, recorder, max_inr
        self.model, self.dimensions = inner.model, inner.dimensions

    async def embed(self, texts: Sequence[str]) -> list[list[float]]:
        spent = sum((c.cost_inr for c in self._recorder.calls), Decimal(0))
        if spent > self._max:
            raise BudgetExceeded(f"spent INR {spent} over the limit INR {self._max}")
        return await self._inner.embed(texts)


def make_embedder(kind: str, settings: Settings, max_cost_inr: Decimal | None) -> Embedder:
    if kind == "fake":
        return LLMEmbedder(
            FakeLLMClient(embed_dimensions=DIMENSIONS), model="fake", dimensions=DIMENSIONS
        )
    recorder = InMemoryRecorder()
    hosted = not is_local_url(settings.embed_base_url)
    if hosted:
        # AGENTS.md section 10: live runs need a ceiling and refuse zero prices.
        if max_cost_inr is None or max_cost_inr <= 0:
            raise SystemExit("a hosted embedding provider needs --max-cost-inr greater than 0")
        if embed_prices(settings).is_zero:
            raise SystemExit("EMBED_PRICE_INR_PER_1M is zero; set the price before a live run")
    client = build_llm_client(
        settings, recorder=recorder, project_id=uuid.uuid4(), agent_run_id=None
    )
    real = LLMEmbedder(client, model=settings.embed_model, dimensions=settings.embed_dimensions)
    if hosted and max_cost_inr is not None:
        return _Budgeted(real, recorder, max_cost_inr)
    return real


async def evaluate(
    refsys: Path, questions: Sequence[Question], embedder: Embedder, database_url: str, k: int
) -> list[Outcome]:
    """Index the checkout in a transaction that is rolled back, then search every question."""
    project = uuid.uuid4()
    with tempfile.TemporaryDirectory() as store:
        ingested = ingest_snapshot(
            kind="local_path",
            path=refsys,
            project_id=project,
            store_root=Path(store),
            clock=lambda: datetime.now(UTC),
        )
        snapshot = ingested.snapshot
        built = await build_chunks(
            Path(snapshot.read_only_path), snapshot.snapshot_id, ingested.files, embedder
        )
        engine = create_async_engine(database_url, poolclass=NullPool)
        try:
            async with engine.connect() as conn:
                transaction = await conn.begin()
                try:
                    await conn.execute(
                        insert(t.snapshot).values(
                            **{**snapshot.model_dump(), "created_at": snapshot.created_at}
                        )
                    )
                    await conn.execute(
                        insert(t.file),
                        [{**f.model_dump(), "project_id": project} for f in ingested.files],
                    )
                    await replace_chunks(
                        conn,
                        project_id=project,
                        snapshot_id=snapshot.snapshot_id,
                        chunks=built.chunks,
                    )
                    outcomes = []
                    for q in questions:
                        hits = await hybrid_search(
                            conn, embedder, snapshot.snapshot_id, q.question, limit=k
                        )
                        outcomes.append(
                            Outcome(
                                q,
                                first_hit_rank(hits, q.expected, k),
                                tuple(f"{h.file_path}:{h.start_line}-{h.end_line}" for h in hits),
                            )
                        )
                finally:
                    await transaction.rollback()  # never keep the reference system's index
        finally:
            await engine.dispose()
    return outcomes


def check_labels(questions: Sequence[Question], refsys: Path) -> list[str]:
    """Problems that make a run meaningless: wrong pin, or an expected range outside its file."""
    problems: list[str] = []
    for q in questions:
        for span in q.expected:
            target = refsys / span.file
            if not target.is_file():
                problems.append(f"{q.id}: {span.file} not found in the checkout")
                continue
            lines = len(target.read_text(encoding="utf-8", errors="replace").splitlines())
            if span.end_line > lines or span.start_line > span.end_line:
                problems.append(
                    f"{q.id}: {span.file} lines {span.start_line}-{span.end_line} invalid"
                )
    return problems


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Retrieval hit@k on a reference system.")
    parser.add_argument("--system", default="jpetstore-6")
    parser.add_argument(
        "--refsys", type=Path, help="checkout directory (default evals/refsys/<system>)"
    )
    parser.add_argument("--embedder", choices=("fake", "configured"), default="fake")
    parser.add_argument("--k", type=int, default=5)
    parser.add_argument("--max-cost-inr", type=Decimal, default=None)
    parser.add_argument("--out", type=Path, help="write the result as JSON")
    parser.add_argument("--allow-unadopted", action="store_true", help="score draft labels")
    args = parser.parse_args(argv)

    refsys = args.refsys or ROOT / "evals" / "refsys" / args.system
    questions = load_questions(DATASET_DIR / f"{args.system}.jsonl")
    if not args.allow_unadopted and any(not q.labelled_by for q in questions):
        print("FAIL: some questions are not adopted by a human labeller (labelled_by is empty)")
        return 2
    if not refsys.is_dir():
        print(f"FAIL: {refsys} not found; run make fetch-refsys")
        return 2
    problems = check_labels(questions, refsys)
    if problems:
        print("FAIL: labels do not match the checkout:\n  " + "\n  ".join(problems))
        return 2

    settings = Settings()  # only now: scoring needs the database and, if asked, the provider
    embedder = make_embedder(args.embedder, settings, args.max_cost_inr)
    outcomes = asyncio.run(evaluate(refsys, questions, embedder, settings.database_url, args.k))
    report = summarise(outcomes)
    report |= {"system": args.system, "embedder": embedder.model, "k": args.k}
    for o in outcomes:
        print(
            f"{'HIT ' if o.rank else 'MISS'} {o.question.id} rank={o.rank}  {o.question.question}"
        )
    low, high = report["wilson_95"]
    print(
        f"hit@{args.k} = {report['hits']}/{report['total']} = {report['hit_rate']:.0%} "
        f"(95% Wilson {low:.2f} to {high:.2f}) with embedder {report['embedder']}"
    )
    if args.embedder == "fake":
        print("NOTE: fake embedder; this is a wiring check, not the retrieval figure.")
    if args.out:
        args.out.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    meets = report["hit_rate"] >= TARGET
    verdict = "met" if meets else "NOT met (write the cause in open-questions.md)"
    print(f"target {TARGET:.0%}: {verdict}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
