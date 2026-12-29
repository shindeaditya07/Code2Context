import asyncio
import json
from datetime import UTC, datetime
from decimal import Decimal
from pathlib import Path
from typing import Any
from uuid import UUID

import pytest
from pydantic import BaseModel

from services.api.llm import FakeLLMClient, chat_structured
from services.api.llm.errors import (
    CircuitOpenError,
    PermanentProviderError,
    StructuredOutputError,
    TransientProviderError,
)
from services.api.llm.fake import FakeLLMError, load_recordings
from services.api.llm.guard import MaskingLLMClient
from services.api.llm.pricing import PriceSchedule
from services.api.llm.prompts import hash_prompt, load_prompt
from services.api.llm.recording import InMemoryRecorder, RecordingLLMClient
from services.api.llm.resilience import CircuitBreaker, ResilientLLMClient, RetryPolicy
from services.api.llm.types import (
    ChatResult,
    ModelMessage,
    PromptRef,
    TokenUsage,
    ToolResult,
    ToolResultMessage,
    ToolSpec,
    UserMessage,
)

PROJECT = UUID(int=1)
RUN = UUID(int=2)


def reply(text: str, tokens: tuple[int, int] = (10, 5)) -> ChatResult:
    return ChatResult(
        message=ModelMessage(text=text),
        usage=TokenUsage(input_tokens=tokens[0], output_tokens=tokens[1]),
        model="fake-model",
        finish_reason="STOP",
    )


def run(coro: Any) -> Any:
    return asyncio.run(coro)


# ---- prompts and prices ---------------------------------------------------------------------


def test_prompt_hash_covers_text_and_tool_descriptions() -> None:
    tool = ToolSpec(name="get_file", description="Read lines.", parameters={"type": "object"})
    changed = tool.model_copy(update={"description": "Read more lines."})
    base = hash_prompt("be careful", [tool])
    assert base == hash_prompt("be careful\r\n".rstrip(), [tool])  # stable
    assert base != hash_prompt("be careless", [tool])
    assert base != hash_prompt("be careful", [changed])  # BR-CC-01
    assert base != hash_prompt("be careful", [])


def test_load_prompt_reads_versioned_file(tmp_path: Path) -> None:
    (tmp_path / "business_rules").mkdir()
    (tmp_path / "business_rules" / "1.0.0.md").write_text("system text")
    text, ref = load_prompt(tmp_path, "business_rules", "1.0.0")
    assert text == "system text" and ref.version == "1.0.0" and ref.hash.startswith("sha256:")
    for agent, version in [("../x", "1.0.0"), ("business_rules", "latest")]:
        with pytest.raises(ValueError):
            load_prompt(tmp_path, agent, version)


def test_cost_is_decimal_inr() -> None:
    prices = PriceSchedule(input_inr_per_1m=Decimal("100"), output_inr_per_1m=Decimal("400"))
    cost = prices.cost_inr(TokenUsage(input_tokens=500_000, output_tokens=250_000))
    assert cost == Decimal("150") and isinstance(cost, Decimal)
    assert PriceSchedule(input_inr_per_1m=Decimal(0), output_inr_per_1m=Decimal(0)).is_zero
    assert not prices.is_zero


# ---- fake client ----------------------------------------------------------------------------


def test_fake_replays_in_order_and_fails_when_exhausted() -> None:
    fake = FakeLLMClient([reply("one"), reply("two")])
    assert run(fake.chat([UserMessage(text="a")], system="s")).message.text == "one"
    assert run(fake.chat([UserMessage(text="b")], system="s")).message.text == "two"
    with pytest.raises(FakeLLMError):
        run(fake.chat([UserMessage(text="c")], system="s"))
    assert len(fake.chat_requests) == 3


def test_fake_embeddings_are_deterministic_unit_vectors() -> None:
    fake = FakeLLMClient(embed_dimensions=16)
    a, b = run(fake.embed(["x", "x"])).vectors
    c = run(fake.embed(["y"])).vectors[0]
    assert a == b and a != c and len(a) == 16
    assert abs(sum(v * v for v in a) - 1) < 1e-9


def test_load_recordings(tmp_path: Path) -> None:
    path = tmp_path / "rec.jsonl"
    path.write_text(json.dumps(reply("hi").model_dump(mode="json")) + "\n\n")
    assert load_recordings(path)[0].message.text == "hi"


# ---- masking guard --------------------------------------------------------------------------


@pytest.mark.rule("BR-SEC-01")
def test_secrets_never_reach_the_provider() -> None:
    secret = "AKIA" + "IOSFODNN7EXAMPLE"
    fake = FakeLLMClient([reply("ok")])
    seen: list[Any] = []
    guarded = MaskingLLMClient(fake, on_masked=seen.append)
    run(
        guarded.chat(
            [
                UserMessage(text=f"key is {secret}"),
                ToolResultMessage(results=(ToolResult(call_id="1", name="t", content=secret),)),
            ],
            system="s",
        )
    )
    run(guarded.embed([f"x {secret}"]))
    fake2 = FakeLLMClient([reply("ok")])
    run(
        MaskingLLMClient(fake2).chat([ModelMessage(text="prior answer")], system="s")
    )  # no callback
    assert fake2.chat_requests[0]["messages"][0].text == "prior answer"
    sent = json.dumps(
        [m.model_dump() for m in fake.chat_requests[0]["messages"]] + fake.embed_requests[0]
    )
    assert secret not in sent
    assert seen and all(e.type == "aws_access_key_id" for batch in seen for e in batch)


# ---- recording ------------------------------------------------------------------------------


def make_recording(inner: Any) -> tuple[RecordingLLMClient, InMemoryRecorder]:
    recorder = InMemoryRecorder()
    ticks = iter([0.0, 0.25, 1.0, 1.5, 2.0, 2.5])
    client = RecordingLLMClient(
        inner,
        recorder,
        project_id=PROJECT,
        agent_run_id=RUN,
        chat_prices=PriceSchedule(input_inr_per_1m=Decimal(100), output_inr_per_1m=Decimal(400)),
        embed_prices=PriceSchedule(input_inr_per_1m=Decimal(10), output_inr_per_1m=Decimal(0)),
        chat_model="m",
        embed_model="e",
        clock=lambda: datetime(2026, 12, 10, tzinfo=UTC),
        timer=lambda: next(ticks),
    )
    return client, recorder


@pytest.mark.rule("BR-OR-04")
def test_every_call_is_recorded_with_model_prompt_tokens_latency_and_cost() -> None:
    client, recorder = make_recording(FakeLLMClient([reply("hi", (1_000_000, 500_000))]))
    prompt = PromptRef(agent="business_rules", version="1.0.0", hash="sha256:abc")
    run(client.chat([UserMessage(text="x")], system="s", temperature=0.2, prompt=prompt))
    call = recorder.calls[0]
    assert (call.model, call.prompt_version, call.prompt_hash) == (
        "fake-model",
        "1.0.0",
        "sha256:abc",
    )
    assert (call.input_tokens, call.output_tokens, call.latency_ms) == (1_000_000, 500_000, 250)
    assert call.cost_inr == Decimal(300) and call.temperature == Decimal("0.2")
    assert call.error_class is None and call.agent_run_id == RUN


def test_failed_call_is_recorded_and_reraised_and_embeddings_are_priced() -> None:
    client, recorder = make_recording(FakeLLMClient([PermanentProviderError("bad")]))
    with pytest.raises(PermanentProviderError):
        run(client.chat([UserMessage(text="x")], system="s"))
    assert recorder.calls[0].error_class == "PermanentProviderError"
    assert recorder.calls[0].cost_inr == 0
    run(client.embed(["abcd" * 1000]))
    assert recorder.calls[1].operation == "embed" and recorder.calls[1].cost_inr > 0
    fresh, rec2 = make_recording(FakeLLMClient())
    with pytest.raises(FakeLLMError):
        run(fresh.chat([], system="s"))
    assert rec2.calls[0].error_class == "FakeLLMError"


def test_failed_embed_is_recorded() -> None:
    class Boom:
        async def embed(self, texts: Any) -> Any:
            raise TransientProviderError("down")

    client, recorder = make_recording(Boom())
    with pytest.raises(TransientProviderError):
        run(client.embed(["x"]))
    assert recorder.calls[0].error_class == "TransientProviderError"


# ---- resilience -----------------------------------------------------------------------------


class Flaky:
    def __init__(self, errors: list[Exception]) -> None:
        self.errors = errors
        self.calls = 0

    async def chat(self, *a: Any, **k: Any) -> ChatResult:
        self.calls += 1
        if self.errors:
            raise self.errors.pop(0)
        return reply("ok")

    async def embed(self, texts: Any) -> Any:
        return await FakeLLMClient().embed(texts)


def resilient(inner: Any, **kw: Any) -> tuple[ResilientLLMClient, list[float]]:
    sleeps: list[float] = []

    async def sleep(seconds: float) -> None:
        sleeps.append(seconds)

    client = ResilientLLMClient(
        inner,
        policy=kw.pop("policy", RetryPolicy(max_attempts=3, base_delay_s=1, max_delay_s=10)),
        breaker=kw.pop("breaker", None),
        sleep=sleep,
        rng=lambda: 0.5,
        **kw,
    )
    return client, sleeps


def test_transient_errors_are_retried_with_jittered_backoff() -> None:
    inner = Flaky([TransientProviderError("429", status=429), TransientProviderError("503")])
    client, sleeps = resilient(inner)
    assert run(client.chat([], system="s")).message.text == "ok"
    assert inner.calls == 3 and sleeps == [0.5, 1.0]  # 0.5 * min(10, 1 * 2**(attempt-1))


def test_retries_are_bounded_then_the_error_surfaces() -> None:
    inner = Flaky([TransientProviderError("x")] * 5)
    client, _ = resilient(inner)
    with pytest.raises(TransientProviderError):
        run(client.chat([], system="s"))
    assert inner.calls == 3


def test_a_breaker_that_trips_inside_one_calls_retries_reports_the_real_error() -> None:
    inner = Flaky([TransientProviderError("provider returned 503", status=503)] * 9)
    policy = RetryPolicy(max_attempts=6, base_delay_s=1, max_delay_s=10)
    client, _ = resilient(inner, policy=policy, breaker=CircuitBreaker(failure_threshold=5))
    with pytest.raises(TransientProviderError, match="503"):
        run(client.chat([], system="s"))
    assert inner.calls == 5  # the breaker stopped the sixth attempt
    with pytest.raises(CircuitOpenError):  # the next call, with no failure of its own, is refused
        run(client.chat([], system="s"))


def test_permanent_errors_are_not_retried() -> None:
    inner = Flaky([PermanentProviderError("400", status=400)])
    client, sleeps = resilient(inner)
    with pytest.raises(PermanentProviderError):
        run(client.chat([], system="s"))
    assert inner.calls == 1 and sleeps == []


def test_a_hung_call_times_out_as_a_transient_error() -> None:
    class Hangs:
        async def chat(self, *a: Any, **k: Any) -> ChatResult:
            await asyncio.sleep(5)
            return reply("late")

    client, _ = resilient(
        Hangs(), policy=RetryPolicy(max_attempts=1, call_timeout_s=0.01), breaker=CircuitBreaker()
    )
    with pytest.raises(TransientProviderError, match="timed out"):
        run(client.chat([], system="s"))


def test_embed_goes_through_the_same_protection() -> None:
    client, _ = resilient(Flaky([]))
    assert len(run(client.embed(["a", "b"])).vectors) == 2


def test_breaker_opens_then_half_opens_then_closes() -> None:
    now = [0.0]
    breaker = CircuitBreaker(failure_threshold=2, cooldown_s=30, timer=lambda: now[0])
    inner = Flaky([TransientProviderError("x")] * 2)
    client, _ = resilient(inner, policy=RetryPolicy(max_attempts=1), breaker=breaker)
    for _ in range(2):
        with pytest.raises(TransientProviderError):
            run(client.chat([], system="s"))
    assert breaker.state == "open"
    with pytest.raises(CircuitOpenError):  # fails fast, provider not called
        run(client.chat([], system="s"))
    assert inner.calls == 2
    now[0] = 31
    assert breaker.state == "half_open"
    assert run(client.chat([], system="s")).message.text == "ok"  # trial succeeds
    assert breaker.state == "closed"


def test_failed_trial_reopens_and_only_one_trial_runs() -> None:
    now = [0.0]
    breaker = CircuitBreaker(failure_threshold=1, cooldown_s=10, timer=lambda: now[0])
    breaker.record_failure()
    now[0] = 11
    breaker.before_call()  # the single trial
    with pytest.raises(CircuitOpenError):
        breaker.before_call()  # a second concurrent call is refused
    breaker.record_failure()
    assert breaker.state == "open"


def test_permanent_error_during_trial_releases_it() -> None:
    now = [0.0]
    breaker = CircuitBreaker(failure_threshold=1, cooldown_s=10, timer=lambda: now[0])
    breaker.record_failure()
    now[0] = 11
    client, _ = resilient(
        Flaky([PermanentProviderError("400")]), policy=RetryPolicy(max_attempts=1), breaker=breaker
    )
    with pytest.raises(PermanentProviderError):
        run(client.chat([], system="s"))
    breaker.before_call()  # not stuck: another trial is allowed


# ---- structured output ----------------------------------------------------------------------


class Answer(BaseModel):
    count: int
    label: str


def test_structured_output_parses() -> None:
    fake = FakeLLMClient([reply('{"count": 2, "label": "x"}')])
    parsed, _ = run(chat_structured(fake, Answer, [UserMessage(text="q")], system="s"))
    assert parsed == Answer(count=2, label="x")
    assert fake.chat_requests[0]["response_schema"]["properties"]["count"]


def test_invalid_output_is_retried_once_with_field_errors_never_values() -> None:
    fake = FakeLLMClient(
        [reply('{"count": "SECRET-VALUE", "label": "x"}'), reply('{"count": 1, "label": "y"}')]
    )
    parsed, _ = run(chat_structured(fake, Answer, [UserMessage(text="q")], system="s"))
    assert parsed.count == 1
    feedback = fake.chat_requests[1]["messages"][-1].text
    assert "count" in feedback and "SECRET-VALUE" not in feedback


def test_second_invalid_output_fails_the_run() -> None:
    fake = FakeLLMClient([reply("not json"), reply("still not json")])
    with pytest.raises(StructuredOutputError):
        run(chat_structured(fake, Answer, [UserMessage(text="q")], system="s"))
    assert len(fake.chat_requests) == 2
