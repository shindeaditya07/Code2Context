import asyncio
from types import SimpleNamespace
from typing import Any
from uuid import UUID

import httpx
import pytest
from google.genai import errors as genai_errors
from google.genai import types
from pydantic import SecretStr

from services.api.llm.errors import (
    EgressRefusedError,
    PermanentProviderError,
    TransientProviderError,
)
from services.api.llm.factory import build_llm_client, check_egress, circuit_breaker, retry_policy
from services.api.llm.gemini import GeminiClient
from services.api.llm.guard import MaskingLLMClient
from services.api.llm.recording import InMemoryRecorder
from services.api.llm.types import (
    Message,
    ModelMessage,
    ToolCall,
    ToolResult,
    ToolResultMessage,
    ToolSpec,
    UserMessage,
)
from services.api.settings import Settings

TOOL = ToolSpec(name="get_file", description="Read lines.", parameters={"type": "object"})


class FakeSdk:
    """Duck-types client.aio.models for the two calls the adapter makes."""

    def __init__(self, generate: Any = None, embed: Any = None) -> None:
        self.generate_calls: list[dict[str, Any]] = []
        self.embed_calls: list[dict[str, Any]] = []
        sdk = self

        async def generate_content(**kw: Any) -> Any:
            sdk.generate_calls.append(kw)
            if isinstance(generate, Exception):
                raise generate
            return generate

        async def embed_content(**kw: Any) -> Any:
            sdk.embed_calls.append(kw)
            if isinstance(embed, Exception):
                raise embed
            return embed(kw) if callable(embed) else embed

        self.aio = SimpleNamespace(
            models=SimpleNamespace(generate_content=generate_content, embed_content=embed_content)
        )


def client(sdk: FakeSdk, **kw: Any) -> GeminiClient:
    return GeminiClient(
        api_key="unused",
        model="gemini-3.5-flash",
        embed_model="gemini-embedding-001",
        embed_dimensions=kw.pop("dims", 4),
        client=sdk,  # type: ignore[arg-type]
        **kw,
    )


def response(parts: list[types.Part], **kw: Any) -> types.GenerateContentResponse:
    return types.GenerateContentResponse(
        candidates=[
            types.Candidate(
                content=types.Content(role="model", parts=parts),
                finish_reason=types.FinishReason.STOP,
            )
        ],
        usage_metadata=types.GenerateContentResponseUsageMetadata(
            prompt_token_count=100,
            candidates_token_count=20,
            thoughts_token_count=30,
            tool_use_prompt_token_count=5,
        ),
        **kw,
    )


def run(coro: Any) -> Any:
    return asyncio.run(coro)


def test_text_reply_counts_thinking_as_output_and_drops_thought_parts() -> None:
    sdk = FakeSdk(response([types.Part(text="hidden", thought=True), types.Part(text='{"a": 1}')]))
    result = run(client(sdk).chat([UserMessage(text="q")], system="sys", temperature=0.2))
    assert result.message.text == '{"a": 1}'
    assert (result.usage.input_tokens, result.usage.output_tokens) == (105, 50)
    assert result.finish_reason == "STOP" and result.model == "gemini-3.5-flash"


def test_request_config_disables_auto_function_calling_and_sets_schema() -> None:
    sdk = FakeSdk(response([types.Part(text="{}")]))
    schema = {"type": "object", "properties": {"a": {"type": "integer"}}}
    run(
        client(sdk).chat(
            [UserMessage(text="q")],
            system="sys",
            tools=[TOOL],
            response_schema=schema,
            temperature=0.3,
        )
    )
    call = sdk.generate_calls[0]
    config: types.GenerateContentConfig = call["config"]
    assert call["model"] == "gemini-3.5-flash"
    assert config.system_instruction == "sys" and config.temperature == 0.3
    assert (
        config.automatic_function_calling is not None and config.automatic_function_calling.disable
    )
    assert config.response_mime_type == "application/json" and config.response_json_schema == schema
    assert config.tools is not None
    tool = config.tools[0]
    assert isinstance(tool, types.Tool)
    declaration = (tool.function_declarations or [])[0]
    assert declaration.name == "get_file" and declaration.parameters_json_schema == {
        "type": "object"
    }


def test_function_call_becomes_tool_call_and_raw_content_is_kept() -> None:
    call = types.Part(
        function_call=types.FunctionCall(id="c1", name="get_file", args={"path": "A.java"})
    )
    result = run(client(FakeSdk(response([call]))).chat([UserMessage(text="q")], system="s"))
    assert result.message.tool_calls == (
        ToolCall(id="c1", name="get_file", arguments={"path": "A.java"}),
    )
    assert isinstance(result.message.raw, types.Content)


def test_history_replays_raw_content_and_sends_tool_results() -> None:
    raw = types.Content(
        role="model",
        parts=[
            types.Part(
                function_call=types.FunctionCall(name="get_file", args={}), thought_signature=b"sig"
            )
        ],
    )
    history: list[Message] = [
        UserMessage(text="q"),
        ModelMessage(tool_calls=(ToolCall(id=None, name="get_file", arguments={}),), raw=raw),
        ToolResultMessage(
            results=(ToolResult(call_id="c1", name="get_file", content="<code>x</code>"),)
        ),
    ]
    sdk = FakeSdk(response([types.Part(text="done")]))
    run(client(sdk).chat(history, system="s"))
    contents = sdk.generate_calls[0]["contents"]
    assert contents[1] is raw  # thought signature survives
    part = contents[2].parts[0]
    assert contents[2].role == "user"
    assert part.function_response.name == "get_file"
    assert part.function_response.response == {"result": "<code>x</code>"}


def test_model_message_without_raw_is_rebuilt_from_text_and_calls() -> None:
    history = [
        ModelMessage(
            text="thinking out loud", tool_calls=(ToolCall(id="1", name="t", arguments={"a": 1}),)
        )
    ]
    sdk = FakeSdk(response([types.Part(text="x")]))
    run(client(sdk).chat(history, system="s"))
    parts = sdk.generate_calls[0]["contents"][0].parts
    assert parts[0].text == "thinking out loud" and parts[1].function_call.args == {"a": 1}


@pytest.mark.parametrize(
    "error,kind",
    [
        (genai_errors.ClientError(429, {}), TransientProviderError),
        (genai_errors.ServerError(503, {}), TransientProviderError),
        (genai_errors.ClientError(400, {}), PermanentProviderError),
        (genai_errors.ClientError(401, {}), PermanentProviderError),
        (httpx.ReadTimeout("slow"), TransientProviderError),
        (httpx.ConnectError("down"), TransientProviderError),
        (ValueError("???"), PermanentProviderError),
    ],
)
def test_errors_are_classified(error: Exception, kind: type[Exception]) -> None:
    with pytest.raises(kind):
        run(client(FakeSdk(error)).chat([UserMessage(text="q")], system="s"))


def test_blocked_or_empty_responses_fail_without_findings() -> None:
    blocked = types.GenerateContentResponse(
        prompt_feedback=types.GenerateContentResponsePromptFeedback(
            block_reason=types.BlockedReason.SAFETY
        )
    )
    with pytest.raises(PermanentProviderError, match="blocked"):
        run(client(FakeSdk(blocked)).chat([UserMessage(text="q")], system="s"))
    with pytest.raises(PermanentProviderError, match="no candidate"):
        run(client(FakeSdk(types.GenerateContentResponse(candidates=[]))).chat([], system="s"))


def embed_response(n: int, dims: int = 4, tokens: int | None = 7) -> types.EmbedContentResponse:
    return types.EmbedContentResponse(
        embeddings=[types.ContentEmbedding(values=[3.0] + [4.0] * (dims - 1)) for _ in range(n)],
        usage_metadata=types.UsageMetadata(prompt_token_count=tokens) if tokens else None,
    )


def test_embed_batches_normalises_and_counts_tokens() -> None:
    sdk = FakeSdk(embed=lambda kw: embed_response(len(kw["contents"])))
    result = run(client(sdk, embed_batch_size=2).embed(["a", "b", "c", "d", "e"]))
    assert len(sdk.embed_calls) == 3 and len(result.vectors) == 5
    assert abs(sum(v * v for v in result.vectors[0]) - 1) < 1e-9
    assert result.usage.input_tokens == 21 and result.model == "gemini-embedding-001"
    config: types.EmbedContentConfig = sdk.embed_calls[0]["config"]
    assert config.output_dimensionality == 4


def test_embed_falls_back_to_an_estimate_without_usage_metadata() -> None:
    sdk = FakeSdk(embed=lambda kw: embed_response(len(kw["contents"]), tokens=None))
    assert run(client(sdk).embed(["abcdefgh"])).usage.input_tokens == 2


def test_embed_rejects_wrong_count_or_dimension() -> None:
    with pytest.raises(PermanentProviderError, match="count"):
        run(client(FakeSdk(embed=embed_response(1))).embed(["a", "b"]))
    with pytest.raises(PermanentProviderError, match="dimension"):
        run(client(FakeSdk(embed=embed_response(1, dims=3))).embed(["a"]))
    with pytest.raises(TransientProviderError):
        run(client(FakeSdk(embed=genai_errors.ServerError(500, {}))).embed(["a"]))


# ---- factory and egress ---------------------------------------------------------------------


def settings(monkeypatch: pytest.MonkeyPatch, **env: str) -> Settings:
    monkeypatch.setenv("DATABASE_URL", "postgresql+asyncpg://u:p@db:5432/x")
    for name in ("LLM_API_KEY", "LLM_PROVIDER", "EGRESS_MODE"):
        monkeypatch.delenv(name, raising=False)
    for key, value in env.items():
        monkeypatch.setenv(key, value)
    return Settings(_env_file=None)


@pytest.mark.rule("BR-SEC-03")
def test_hosted_providers_are_refused_when_egress_is_none(monkeypatch: pytest.MonkeyPatch) -> None:
    refused = settings(monkeypatch, EGRESS_MODE="none", LLM_API_KEY="k")
    with pytest.raises(EgressRefusedError):
        check_egress(refused)
    with pytest.raises(EgressRefusedError):
        build_llm_client(
            refused, recorder=InMemoryRecorder(), project_id=UUID(int=1), agent_run_id=None
        )
    check_egress(settings(monkeypatch, EGRESS_MODE="hosted"))


def test_factory_builds_the_masking_stack_and_needs_a_key(monkeypatch: pytest.MonkeyPatch) -> None:
    ok = settings(monkeypatch, LLM_API_KEY="not-a-real-key")  # pragma: allowlist secret
    built = build_llm_client(
        ok, recorder=InMemoryRecorder(), project_id=UUID(int=1), agent_run_id=None
    )
    assert isinstance(built, MaskingLLMClient)
    with pytest.raises(PermanentProviderError, match="LLM_API_KEY"):
        build_llm_client(
            settings(monkeypatch),
            recorder=InMemoryRecorder(),
            project_id=UUID(int=1),
            agent_run_id=None,
        )
    with pytest.raises(PermanentProviderError, match="only gemini and openai_compat"):
        build_llm_client(
            settings(monkeypatch, LLM_PROVIDER="other", LLM_API_KEY="k"),
            recorder=InMemoryRecorder(),
            project_id=UUID(int=1),
            agent_run_id=None,
        )


def test_retry_policy_comes_from_settings_and_defaults_fail_fast(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    default = retry_policy(settings(monkeypatch))
    assert (default.max_attempts, default.base_delay_s, default.max_delay_s) == (3, 1.0, 20.0)
    tuned = retry_policy(
        settings(
            monkeypatch,
            LLM_MAX_ATTEMPTS="6",
            LLM_RETRY_BASE_DELAY_SECONDS="5",
            LLM_RETRY_MAX_DELAY_SECONDS="40",
            LLM_TIMEOUT_SECONDS="300",
        )
    )
    assert (tuned.max_attempts, tuned.base_delay_s, tuned.max_delay_s) == (6, 5.0, 40.0)
    assert tuned.call_timeout_s == 300.0
    with pytest.raises(ValueError, match="llm_max_attempts"):
        settings(monkeypatch, LLM_MAX_ATTEMPTS="0")  # at least one attempt


def test_the_breaker_threshold_stays_above_the_attempts_per_call(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    assert circuit_breaker(settings(monkeypatch))._threshold == 5
    assert circuit_breaker(settings(monkeypatch, LLM_MAX_ATTEMPTS="8"))._threshold == 9


def test_api_key_is_a_secret_in_settings(monkeypatch: pytest.MonkeyPatch) -> None:
    s = settings(monkeypatch, LLM_API_KEY="not-a-real-key")  # pragma: allowlist secret
    assert isinstance(s.llm_api_key, SecretStr)
    assert "not-a-real-key" not in repr(s)
