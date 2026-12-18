"""Embedder interface (build-plan 2.2, ADR 0004).

`Embedder` is what indexing and search depend on. The only implementation, `LLMEmbedder`, sits on
the `LLMClient` interface, so local and hosted embeddings are a configuration choice (provider,
base URL, model), not two code paths (AGENTS.md section 5). A fake embedder for tests is an
`LLMEmbedder` over `FakeLLMClient`, whose vectors are deterministic and unit length.
"""

import math
from collections.abc import Sequence
from typing import Protocol

from services.api.llm import LLMClient

from .errors import EmbeddingError

DEFAULT_BATCH_SIZE = 64


class Embedder(Protocol):
    model: str
    dimensions: int

    async def embed(self, texts: Sequence[str]) -> list[list[float]]: ...


class LLMEmbedder:
    """Embeds through an LLMClient and checks what comes back (fail closed)."""

    def __init__(
        self,
        client: LLMClient,
        *,
        model: str,
        dimensions: int,
        batch_size: int = DEFAULT_BATCH_SIZE,
    ) -> None:
        if dimensions <= 0 or batch_size <= 0:
            raise ValueError("dimensions and batch_size must be positive")
        self._client = client
        self.model = model
        self.dimensions = dimensions
        self._batch = batch_size

    async def embed(self, texts: Sequence[str]) -> list[list[float]]:
        out: list[list[float]] = []
        for i in range(0, len(texts), self._batch):
            batch = texts[i : i + self._batch]
            result = await self._client.embed(batch)
            if len(result.vectors) != len(batch):
                raise EmbeddingError("embedder returned a different number of vectors")
            for vector in result.vectors:
                if len(vector) != self.dimensions:
                    raise EmbeddingError(
                        f"embedding has {len(vector)} dimensions, expected {self.dimensions}"
                    )
                if not all(math.isfinite(v) for v in vector):
                    raise EmbeddingError("embedding contains a non-finite value")
                out.append(list(vector))
        return out
