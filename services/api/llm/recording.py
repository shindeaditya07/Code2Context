"""Call recording: model, prompt version and hash, temperature, tokens, latency and INR cost for
every call, successful or not (BR-OR-04, spec FR-15)."""

from collections.abc import Callable, Sequence
from datetime import UTC, datetime
from decimal import Decimal
from time import monotonic
from typing import Any, Protocol
from uuid import UUID, uuid4

from pydantic import BaseModel, ConfigDict

from .pricing import PriceSchedule
from .types import ChatResult, EmbedResult, LLMClient, Message, PromptRef, ToolSpec


class CallRecord(BaseModel):
    """One row of model_call. Never holds prompt text, source text or completions."""

    model_config = ConfigDict(extra="forbid", frozen=True)
    model_call_id: UUID
    project_id: UUID
    agent_run_id: UUID | None
    operation: str
    model: str
    prompt_version: str | None
    prompt_hash: str | None
    temperature: Decimal | None
    input_tokens: int
    output_tokens: int
    latency_ms: int
    cost_inr: Decimal
    error_class: str | None
    created_at: datetime


class CallRecorder(Protocol):
    async def record(self, call: CallRecord) -> None: ...


class InMemoryRecorder:
    """Test and eval recorder."""

    def __init__(self) -> None:
        self.calls: list[CallRecord] = []

    async def record(self, call: CallRecord) -> None:
        self.calls.append(call)


class RecordingLLMClient:
    """Records every call, then returns the result or re-raises the error unchanged."""

    def __init__(
        self,
        inner: LLMClient,
        recorder: CallRecorder,
        *,
        project_id: UUID,
        agent_run_id: UUID | None,
        chat_prices: PriceSchedule,
        embed_prices: PriceSchedule,
        chat_model: str,
        embed_model: str,
        clock: Callable[[], datetime] = lambda: datetime.now(UTC),
        timer: Callable[[], float] = monotonic,
    ) -> None:
        self._inner = inner
        self._recorder = recorder
        self._ids = (project_id, agent_run_id)
        self._prices = {"chat": chat_prices, "embed": embed_prices}
        self._models = {"chat": chat_model, "embed": embed_model}
        self._clock = clock
        self._timer = timer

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
        started = self._timer()
        try:
            result = await self._inner.chat(
                messages,
                system=system,
                tools=tools,
                response_schema=response_schema,
                temperature=temperature,
                prompt=prompt,
            )
        except Exception as exc:
            await self._record("chat", started, None, None, type(exc).__name__, temperature, prompt)
            raise
        await self._record("chat", started, result.model, result.usage, None, temperature, prompt)
        return result

    async def embed(self, texts: Sequence[str]) -> EmbedResult:
        started = self._timer()
        try:
            result = await self._inner.embed(texts)
        except Exception as exc:
            await self._record("embed", started, None, None, type(exc).__name__, None, None)
            raise
        await self._record("embed", started, result.model, result.usage, None, None, None)
        return result

    async def _record(
        self,
        operation: str,
        started: float,
        model: str | None,
        usage: Any,
        error_class: str | None,
        temperature: float | None,
        prompt: PromptRef | None,
    ) -> None:
        input_tokens = usage.input_tokens if usage else 0
        output_tokens = usage.output_tokens if usage else 0
        cost = self._prices[operation].cost_inr(usage) if usage else Decimal(0)
        await self._recorder.record(
            CallRecord(
                model_call_id=uuid4(),
                project_id=self._ids[0],
                agent_run_id=self._ids[1],
                operation=operation,
                model=model or self._models[operation],
                prompt_version=prompt.version if prompt else None,
                prompt_hash=prompt.hash if prompt else None,
                temperature=None if temperature is None else Decimal(str(temperature)),
                input_tokens=input_tokens,
                output_tokens=output_tokens,
                latency_ms=max(0, round((self._timer() - started) * 1000)),
                cost_inr=cost,
                error_class=error_class,
                created_at=self._clock(),
            )
        )
