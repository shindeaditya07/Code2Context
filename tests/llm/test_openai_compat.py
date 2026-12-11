import asyncio
import functools
import json
import math
from typing import Any
from uuid import UUID

import httpx
import pytest

from services.api.llm.errors import (
    EgressRefusedError,
    PermanentProviderError,
    TransientProviderError,
)
from services.api.llm.factory import SplitLLMClient, build_llm_client, check_egress, is_local_url
from services.api.llm.guard import MaskingLLMClient
from services.api.llm.openai_compat import OpenAICompatClient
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


def sync(fn: Any) -> Any:
    """Run an async test body; the suite has no async plugin (same style as test_llm)."""

    @functools.wraps(fn)
    def wrapper(*args: Any, **kwargs: Any) -> None:
        asyncio.run(fn(*args, **kwargs))

    return wrapper


TOOL = ToolSpec(name="get_file", description="Read lines.", parameters={"type": "object"})


def make(handler: Any, **kwargs: Any) -> OpenAICompatClient:
    http = httpx.AsyncClient(base_url="http://local/v1", transport=httpx.MockTransport(handler))
    return OpenAICompatClient(
        base_url="http://local/v1",
        model="m",
        embed_model="e",
        embed_dimensions=3,
        client=http,
        **kwargs,
    )


def chat_reply(message: dict[str, Any]) -> dict[str, Any]:
    return {
        "model": "m-served",
        "choices": [{"message": message, "finish_reason": "stop"}],
        "usage": {"prompt_tokens": 7, "completion_tokens": 3},
    }


@sync
async def test_chat_request_shape_and_result() -> None:
    seen: list[dict[str, Any]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        assert request.url.path == "/v1/chat/completions"
        seen.append(json.loads(request.content))
        return httpx.Response(200, json=chat_reply({"content": "hi"}))

    client = make(handler)
    result = await client.chat(
        [UserMessage(text="q")],
        system="sys",
        tools=[TOOL],
        response_schema={"type": "object"},
        temperature=0.1,
    )
    body = seen[0]
    assert body["messages"][0] == {"role": "system", "content": "sys"}
    assert body["tools"][0]["function"]["name"] == "get_file"
    assert body["response_format"]["json_schema"]["schema"] == {"type": "object"}
    assert "tool_choice" not in body
    assert body["stream"] is False
    assert result.message.text == "hi"
    assert (result.usage.input_tokens, result.usage.output_tokens) == (7, 3)
    assert result.model == "m-served"


@sync
async def test_tool_calls_and_history_round_trip() -> None:
    seen: list[dict[str, Any]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(json.loads(request.content))
        if len(seen) == 1:
            call = {
                "id": "c1",
                "function": {"name": "get_file", "arguments": '{"path": "A.java"}'},
            }
            return httpx.Response(200, json=chat_reply({"content": None, "tool_calls": [call]}))
        dict_args = {"function": {"name": "get_file", "arguments": {"path": "B"}}}
        return httpx.Response(200, json=chat_reply({"tool_calls": [dict_args]}))

    client = make(handler)
    first = await client.chat([UserMessage(text="q")], system="s", tools=[TOOL])
    call = first.message.tool_calls[0]
    assert call.arguments == {"path": "A.java"}
    history: list[Message] = [
        UserMessage(text="q"),
        ModelMessage(
            text=None, tool_calls=(call, ToolCall(id=None, name="get_file", arguments={}))
        ),
        ToolResultMessage(results=(ToolResult(call_id="c1", name="get_file", content="x"),)),
    ]
    second = await client.chat(history, system="s", tools=[TOOL])
    assert second.message.tool_calls[0].arguments == {"path": "B"}
    wire = seen[1]["messages"]
    assert wire[2]["tool_calls"][0]["function"]["arguments"] == '{"path": "A.java"}'
    assert wire[2]["tool_calls"][1]["id"] == "call_1"
    assert wire[3] == {"role": "tool", "tool_call_id": "c1", "name": "get_file", "content": "x"}


@pytest.mark.parametrize("arguments", ["{not json", "[1]", 5])
@sync
async def test_bad_tool_arguments_fail_closed(arguments: Any) -> None:
    call = {"function": {"name": "get_file", "arguments": arguments}}

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json=chat_reply({"tool_calls": [call]}))

    with pytest.raises(PermanentProviderError):
        await make(handler).chat([UserMessage(text="q")], system="s", tools=[TOOL])


@sync
async def test_empty_arguments_string_means_no_arguments() -> None:
    call = {"function": {"name": "get_file", "arguments": ""}}

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json=chat_reply({"tool_calls": [call]}))

    result = await make(handler).chat([UserMessage(text="q")], system="s")
    assert result.message.tool_calls[0].arguments == {}


@pytest.mark.parametrize(
    ("status", "expected"),
    [
        (408, TransientProviderError),
        (429, TransientProviderError),
        (503, TransientProviderError),
        (400, PermanentProviderError),
        (404, PermanentProviderError),
    ],
)
@sync
async def test_status_mapping(status: int, expected: type[Exception]) -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(status, json={})

    with pytest.raises(expected):
        await make(handler).chat([UserMessage(text="q")], system="s")


@sync
async def test_transport_errors_and_bad_bodies() -> None:
    def refused(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("refused")

    def timed_out(request: httpx.Request) -> httpx.Response:
        raise httpx.ReadTimeout("slow")

    def not_json(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, content=b"<html>")

    def wrong_shape(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json={"choices": []})

    for handler in (refused, timed_out):
        with pytest.raises(TransientProviderError):
            await make(handler).chat([UserMessage(text="q")], system="s")
    for handler in (not_json, wrong_shape):
        with pytest.raises(PermanentProviderError):
            await make(handler).chat([UserMessage(text="q")], system="s")


@sync
async def test_embeddings_batch_order_and_normalise() -> None:
    requests: list[dict[str, Any]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content)
        requests.append(body)
        data = [
            {"index": i, "embedding": [3.0, 4.0, 0.0] if t != "zero" else [0.0, 0.0, 0.0]}
            for i, t in enumerate(body["input"])
        ]
        return httpx.Response(
            200, json={"data": list(reversed(data)), "usage": {"prompt_tokens": 5}}
        )

    client = make(handler, embed_batch_size=2)
    result = await client.embed(["a", "zero", "c"])
    assert [len(r["input"]) for r in requests] == [2, 1]
    assert requests[0]["dimensions"] == 3
    assert math.isclose(sum(v * v for v in result.vectors[0]), 1.0)
    assert result.vectors[1] == (0.0, 0.0, 0.0)
    assert result.usage.input_tokens == 10


@sync
async def test_embedding_validation_and_token_estimate() -> None:
    def wrong_dim(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json={"data": [{"embedding": [1.0]}]})

    def wrong_count(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json={"data": []})

    def bad_shape(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json={"nope": 1})

    for handler in (wrong_dim, wrong_count, bad_shape):
        with pytest.raises(PermanentProviderError):
            await make(handler).embed(["a"])

    def no_usage(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json={"data": [{"embedding": [1.0, 0.0, 0.0]}]})

    result = await make(no_usage).embed(["abcdefgh"])
    assert result.usage.input_tokens == 2


def test_api_key_becomes_bearer_header() -> None:
    client = OpenAICompatClient(
        base_url="http://local/v1/", model="m", embed_model="e", embed_dimensions=3, api_key="k"
    )
    assert client._http.headers["Authorization"] == "Bearer k"
    assert str(client._http.base_url) == "http://local/v1/"


@pytest.mark.parametrize(
    ("url", "local"),
    [
        ("http://localhost:11434/v1", True),
        ("http://127.0.0.1:8000/v1", True),
        ("http://[::1]:8000/v1", True),
        ("http://192.168.1.20:8000/v1", True),
        ("http://host.docker.internal:11434/v1", True),
        ("https://api.example.com/v1", False),
        ("http://8.8.8.8/v1", False),
        ("", False),
        (None, False),
    ],
)
def test_is_local_url(url: str | None, local: bool) -> None:
    assert is_local_url(url) is local


def settings(monkeypatch: pytest.MonkeyPatch, **env: str) -> Settings:
    monkeypatch.setenv("DATABASE_URL", "postgresql+asyncpg://u:p@db:5432/x")
    for name in (
        "LLM_API_KEY",
        "LLM_PROVIDER",
        "LLM_BASE_URL",
        "EMBED_PROVIDER",
        "EMBED_BASE_URL",
        "EMBED_API_KEY",
        "EGRESS_MODE",
    ):
        monkeypatch.delenv(name, raising=False)
    for key, value in env.items():
        monkeypatch.setenv(key, value)
    return Settings(_env_file=None)


LOCAL = {
    "LLM_PROVIDER": "openai_compat",
    "LLM_BASE_URL": "http://localhost:11434/v1",
    "EMBED_PROVIDER": "openai_compat",
    "EMBED_BASE_URL": "http://localhost:11434/v1",
}


@pytest.mark.rule("BR-SEC-03")
def test_local_server_passes_egress_none_but_remote_and_gemini_do_not(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    check_egress(settings(monkeypatch, EGRESS_MODE="none", **LOCAL))
    remote = {**LOCAL, "LLM_BASE_URL": "https://api.example.com/v1"}
    with pytest.raises(EgressRefusedError):
        check_egress(settings(monkeypatch, EGRESS_MODE="none", **remote))
    mixed = {**LOCAL, "EMBED_PROVIDER": "gemini"}
    with pytest.raises(EgressRefusedError, match="gemini"):
        check_egress(settings(monkeypatch, EGRESS_MODE="none", **mixed))


def test_factory_builds_local_and_split_stacks(monkeypatch: pytest.MonkeyPatch) -> None:
    def build(s: Settings) -> Any:
        return build_llm_client(
            s, recorder=InMemoryRecorder(), project_id=UUID(int=1), agent_run_id=None
        )

    assert isinstance(build(settings(monkeypatch, **LOCAL)), MaskingLLMClient)
    mixed = {**LOCAL, "EMBED_PROVIDER": "gemini", "LLM_API_KEY": "k"}
    assert isinstance(build(settings(monkeypatch, **mixed)), MaskingLLMClient)
    no_url = {**LOCAL, "LLM_BASE_URL": ""}
    with pytest.raises(PermanentProviderError, match="LLM_BASE_URL"):
        build(settings(monkeypatch, **no_url))
    no_embed_url = {k: v for k, v in LOCAL.items() if k != "EMBED_BASE_URL"}
    with pytest.raises(PermanentProviderError, match="EMBED_BASE_URL"):
        build(settings(monkeypatch, **no_embed_url))
    with pytest.raises(PermanentProviderError, match="gemini and openai_compat"):
        build(settings(monkeypatch, LLM_PROVIDER="other"))
    keyed = settings(monkeypatch, EMBED_API_KEY="e", **LOCAL)
    assert keyed.embed_api_key is not None


@sync
async def test_split_client_routes_each_call() -> None:
    def chat_handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json=chat_reply({"content": "from chat"}))

    def embed_handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json={"data": [{"embedding": [1.0, 0.0, 0.0]}]})

    split = SplitLLMClient(make(chat_handler), make(embed_handler))
    assert (await split.chat([UserMessage(text="q")], system="s")).message.text == "from chat"
    assert (await split.embed(["x"])).vectors == ((1.0, 0.0, 0.0),)
