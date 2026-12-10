"""FakeLLMClient: replays recorded outputs; CI makes no live model calls (AGENTS.md section 10)."""

import hashlib
import json
import struct
from collections.abc import Sequence
from pathlib import Path
from typing import Any

from .types import ChatResult, EmbedResult, Message, PromptRef, TokenUsage, ToolSpec


class FakeLLMError(AssertionError):
    """The test asked for more model output than was recorded."""


class FakeLLMClient:
    """Returns queued ChatResults (or raises queued exceptions) in order. Records every request."""

    def __init__(
        self,
        chat_responses: Sequence[ChatResult | Exception] = (),
        *,
        embed_dimensions: int = 768,
        model: str = "fake-model",
    ) -> None:
        self._queue = list(chat_responses)
        self._dims = embed_dimensions
        self._model = model
        self.chat_requests: list[dict[str, Any]] = []
        self.embed_requests: list[list[str]] = []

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
        self.chat_requests.append(
            {
                "messages": list(messages),
                "system": system,
                "tools": list(tools),
                "response_schema": response_schema,
                "temperature": temperature,
                "prompt": prompt,
            }
        )
        if not self._queue:
            raise FakeLLMError("no recorded chat response left")
        item = self._queue.pop(0)
        if isinstance(item, Exception):
            raise item
        return item

    async def embed(self, texts: Sequence[str]) -> EmbedResult:
        self.embed_requests.append(list(texts))
        vectors = tuple(_vector(t, self._dims) for t in texts)
        tokens = sum(max(1, len(t) // 4) for t in texts)
        return EmbedResult(
            vectors=vectors,
            usage=TokenUsage(input_tokens=tokens, output_tokens=0),
            model=self._model,
        )


def _vector(text: str, dims: int) -> tuple[float, ...]:
    """Deterministic unit-length pseudo-embedding: equal text gives an equal vector."""
    raw: list[float] = []
    counter = 0
    while len(raw) < dims:
        digest = hashlib.sha256(f"{counter}:{text}".encode()).digest()
        raw.extend(v / 2**31 - 1 for v in struct.unpack(">8i", digest))
        counter += 1
    raw = raw[:dims]
    norm = sum(v * v for v in raw) ** 0.5 or 1.0
    return tuple(v / norm for v in raw)


def load_recordings(path: Path) -> list[ChatResult]:
    """Load recorded chat results from JSON Lines (one ChatResult per line)."""
    return [
        ChatResult.model_validate(json.loads(line))
        for line in path.read_text(encoding="utf-8").splitlines()
        if line.strip()
    ]
