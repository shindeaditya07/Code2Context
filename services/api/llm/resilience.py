"""Timeouts, bounded retries with jittered backoff, and a circuit breaker (AGENTS.md section 4.5).

Only transient errors (429, 5xx, timeout, transport) are retried. Every other error fails at once.
A sustained outage opens the breaker, so agent runs fail quickly instead of queueing behind retries.
"""

import asyncio
import random
from collections.abc import Awaitable, Callable, Sequence
from dataclasses import dataclass
from time import monotonic
from typing import Any

from .errors import CircuitOpenError, TransientProviderError
from .types import ChatResult, EmbedResult, LLMClient, Message, PromptRef, ToolSpec


@dataclass(frozen=True)
class RetryPolicy:
    max_attempts: int = 3
    base_delay_s: float = 1.0
    max_delay_s: float = 20.0
    call_timeout_s: float = 120.0


class CircuitBreaker:
    """closed -> open after N consecutive transient failures -> half-open after the cooldown."""

    def __init__(
        self,
        failure_threshold: int = 5,
        cooldown_s: float = 30.0,
        timer: Callable[[], float] = monotonic,
    ) -> None:
        self._threshold = failure_threshold
        self._cooldown = cooldown_s
        self._timer = timer
        self._failures = 0
        self._opened_at: float | None = None
        self._trial_in_flight = False

    @property
    def state(self) -> str:
        if self._opened_at is None:
            return "closed"
        if self._timer() - self._opened_at >= self._cooldown:
            return "half_open"
        return "open"

    def before_call(self) -> None:
        state = self.state
        if state == "open" or (state == "half_open" and self._trial_in_flight):
            raise CircuitOpenError("model provider circuit is open")
        if state == "half_open":
            self._trial_in_flight = True

    def record_success(self) -> None:
        self._failures = 0
        self._opened_at = None
        self._trial_in_flight = False

    def release_trial(self) -> None:
        """A non-transient error ended a half-open trial: it says nothing about provider health."""
        self._trial_in_flight = False

    def record_failure(self) -> None:
        self._trial_in_flight = False
        self._failures += 1
        if self._opened_at is not None or self._failures >= self._threshold:
            self._opened_at = self._timer()


class ResilientLLMClient:
    def __init__(
        self,
        inner: LLMClient,
        *,
        policy: RetryPolicy = RetryPolicy(),  # noqa: B008 - frozen dataclass
        breaker: CircuitBreaker | None = None,
        sleep: Callable[[float], Awaitable[None]] = asyncio.sleep,
        rng: Callable[[], float] = random.random,
    ) -> None:
        self._inner = inner
        self._policy = policy
        self._breaker = breaker or CircuitBreaker()
        self._sleep = sleep
        self._rng = rng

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
        return await self._call(
            lambda: self._inner.chat(
                messages,
                system=system,
                tools=tools,
                response_schema=response_schema,
                temperature=temperature,
                prompt=prompt,
            )
        )

    async def embed(self, texts: Sequence[str]) -> EmbedResult:
        return await self._call(lambda: self._inner.embed(texts))

    async def _call[T](self, make: Callable[[], Awaitable[T]]) -> T:
        failure: TransientProviderError | None = None
        for attempt in range(1, self._policy.max_attempts + 1):
            try:
                self._breaker.before_call()
            except CircuitOpenError:
                if failure is not None:
                    # The breaker tripped on this call's own failures: report what failed, not that
                    # the breaker opened, so the cause is visible.
                    raise failure from None
                raise
            try:
                async with asyncio.timeout(self._policy.call_timeout_s):
                    result = await make()
            except TimeoutError as exc:
                failure = TransientProviderError("call timed out")
                failure.__cause__ = exc
            except TransientProviderError as exc:
                failure = exc
            except BaseException:
                self._breaker.release_trial()
                raise
            else:
                self._breaker.record_success()
                return result
            self._breaker.record_failure()
            if attempt == self._policy.max_attempts:
                raise failure
            ceiling = min(self._policy.max_delay_s, self._policy.base_delay_s * 2 ** (attempt - 1))
            await self._sleep(self._rng() * ceiling)  # full jitter
        raise AssertionError("unreachable")  # pragma: no cover
