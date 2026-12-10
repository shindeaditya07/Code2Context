"""Masking at the model boundary (BR-SEC-01, BR-IN-05; AGENTS.md invariant 9).

Tools already mask what they return. This wrapper is the second line: no user message, tool result
or embedding input reaches a provider without passing mask_text. The system prompt is ours and is
not masked, so its hash stays meaningful.
"""

from collections.abc import Callable, Sequence
from typing import Any

from services.api.masking import mask_text
from services.api.models.runs import MaskingEvent

from .types import (
    ChatResult,
    EmbedResult,
    LLMClient,
    Message,
    ModelMessage,
    PromptRef,
    ToolResult,
    ToolResultMessage,
    ToolSpec,
    UserMessage,
)

OnMasked = Callable[[Sequence[MaskingEvent]], None]


class MaskingLLMClient:
    def __init__(self, inner: LLMClient, on_masked: OnMasked | None = None) -> None:
        self._inner = inner
        self._on_masked = on_masked

    def _mask(self, text: str) -> str:
        result = mask_text(text)
        if result.events and self._on_masked:
            self._on_masked(result.events)  # type and count only
        return result.text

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
        safe: list[Message] = []
        for message in messages:
            if isinstance(message, UserMessage):
                safe.append(message.model_copy(update={"text": self._mask(message.text)}))
            elif isinstance(message, ToolResultMessage):
                results = tuple(
                    ToolResult(call_id=r.call_id, name=r.name, content=self._mask(r.content))
                    for r in message.results
                )
                safe.append(message.model_copy(update={"results": results}))
            elif isinstance(message, ModelMessage):
                safe.append(message)
        return await self._inner.chat(
            safe,
            system=system,
            tools=tools,
            response_schema=response_schema,
            temperature=temperature,
            prompt=prompt,
        )

    async def embed(self, texts: Sequence[str]) -> EmbedResult:
        return await self._inner.embed([self._mask(t) for t in texts])
