"""Retrieval eval run (build-plan 2.6): it indexes in a transaction that is rolled back."""

import os
from pathlib import Path

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import create_async_engine
from sqlalchemy.pool import NullPool

from evals import retrieval
from evals.retrieval import Question, Span
from services.api.db import schema as t
from services.api.indexing import LLMEmbedder
from services.api.llm.fake import FakeLLMClient
from tests.aio import sync

TINY = Path(__file__).resolve().parents[1] / "fixtures" / "tiny"


@sync
async def test_run_searches_the_checkout_and_keeps_no_rows(migrated: None) -> None:  # noqa: F811
    q = Question(
        id="RQ-T1",
        system="tiny",
        snapshot="x",
        question="Shipped orders cannot be cancelled",
        expected=[
            Span(file="src/main/java/demo/orders/OrderService.java", start_line=10, end_line=14)
        ],
        labelled_by="h",
        labelled_on="2026-12-18",
    )
    url = os.environ["TEST_DATABASE_URL"]
    embedder = LLMEmbedder(FakeLLMClient(embed_dimensions=768), model="fake", dimensions=768)
    (outcome,) = await retrieval.evaluate(TINY, [q], embedder, url, k=5)
    assert outcome.rank is not None and outcome.top
    engine = create_async_engine(url, poolclass=NullPool)
    async with engine.connect() as conn:  # rolled back: nothing of the reference system remains
        count = (await conn.execute(select(func.count()).select_from(t.chunk))).scalar_one()
    await engine.dispose()
    assert count == 0
