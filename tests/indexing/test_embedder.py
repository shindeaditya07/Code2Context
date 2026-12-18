import math

import pytest

from services.api.indexing import EmbeddingError, LLMEmbedder
from services.api.llm.fake import FakeLLMClient
from services.api.llm.types import EmbedResult, TokenUsage
from tests.aio import sync


class BadClient(FakeLLMClient):
    def __init__(self, vectors: tuple[tuple[float, ...], ...]) -> None:
        super().__init__()
        self._bad = vectors

    async def embed(self, texts):  # type: ignore[no-untyped-def]
        return EmbedResult(
            vectors=self._bad, usage=TokenUsage(input_tokens=1, output_tokens=0), model="x"
        )


@sync
async def test_fake_embedder_is_deterministic_unit_length_and_batched() -> None:
    fake = FakeLLMClient(embed_dimensions=8)
    emb = LLMEmbedder(fake, model="fake", dimensions=8, batch_size=2)
    a = await emb.embed(["a", "b", "c"])
    b = await emb.embed(["a", "b", "c"])
    assert a == b and len(a) == 3
    assert all(math.isclose(sum(v * v for v in vec), 1.0, rel_tol=1e-9) for vec in a)
    assert [len(r) for r in fake.embed_requests] == [2, 1, 2, 1]  # batches of 2


@sync
async def test_empty_input_makes_no_call() -> None:
    fake = FakeLLMClient()
    assert await LLMEmbedder(fake, model="m", dimensions=768).embed([]) == []
    assert fake.embed_requests == []


@sync
async def test_wrong_dimension_fails_closed() -> None:
    with pytest.raises(EmbeddingError, match="dimensions"):
        await LLMEmbedder(BadClient(((0.1, 0.2),)), model="m", dimensions=3).embed(["x"])


@sync
async def test_wrong_count_fails_closed() -> None:
    with pytest.raises(EmbeddingError, match="number"):
        await LLMEmbedder(BadClient(()), model="m", dimensions=3).embed(["x"])


@sync
async def test_non_finite_value_fails_closed() -> None:
    with pytest.raises(EmbeddingError, match="non-finite"):
        await LLMEmbedder(BadClient(((math.nan, 0.0, 0.0),)), model="m", dimensions=3).embed(["x"])


def test_bad_configuration_is_refused() -> None:
    with pytest.raises(ValueError):
        LLMEmbedder(FakeLLMClient(), model="m", dimensions=0)
