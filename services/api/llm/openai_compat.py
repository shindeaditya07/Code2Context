"""Adapter for any OpenAI-compatible server: Ollama, vLLM, llama.cpp server, LM Studio (ADR 0003).

The chat-completions and embeddings request shapes are the standard OpenAI ones. Ollama's page
lists tools, response_format and /v1/embeddings (with `dimensions`) as supported; it does not list
`tool_choice` (we never send it). Whether a given local model honours a JSON schema, or a schema
together with tools, depends on the server and model and must be checked by the smoke script.
"""

import json
import math
from collections.abc import Sequence
from typing import Any

import httpx

from .errors import PermanentProviderError, TransientProviderError
from .types import (
    ChatResult,
    EmbedResult,
    Message,
    ModelMessage,
    PromptRef,
    TokenUsage,
    ToolCall,
    ToolSpec,
)

_TRANSIENT_STATUS = {408, 429}


class OpenAICompatClient:
    def __init__(
        self,
        *,
        base_url: str,
        model: str,
        embed_model: str,
        embed_dimensions: int,
        api_key: str | None = None,
        timeout_s: float = 300.0,  # CPU inference is slow; Resilient applies its own cap too
        embed_batch_size: int = 64,
        client: httpx.AsyncClient | None = None,
    ) -> None:
        headers = {"Authorization": f"Bearer {api_key}"} if api_key else {}
        self._http = client or httpx.AsyncClient(
            base_url=base_url.rstrip("/"), headers=headers, timeout=httpx.Timeout(timeout_s)
        )
        self._model = model
        self._embed_model = embed_model
        self._dims = embed_dimensions
        self._batch = embed_batch_size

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
        body: dict[str, Any] = {
            "model": self._model,
            "messages": [{"role": "system", "content": system}, *_to_wire(messages)],
            "temperature": temperature,
            "stream": False,
        }
        if tools:
            body["tools"] = [
                {
                    "type": "function",
                    "function": {
                        "name": t.name,
                        "description": t.description,
                        "parameters": t.parameters,
                    },
                }
                for t in tools
            ]
        if response_schema is not None:
            body["response_format"] = {
                "type": "json_schema",
                "json_schema": {"name": "output", "schema": response_schema, "strict": True},
            }
        data = await self._post("/chat/completions", body)
        try:
            choice = data["choices"][0]
            message = choice["message"]
            calls = tuple(_parse_call(c) for c in message.get("tool_calls") or [])
            usage = data.get("usage") or {}
            return ChatResult(
                message=ModelMessage(text=message.get("content") or None, tool_calls=calls),
                usage=TokenUsage(
                    input_tokens=int(usage.get("prompt_tokens") or 0),
                    output_tokens=int(usage.get("completion_tokens") or 0),
                ),
                model=str(data.get("model") or self._model),
                finish_reason=str(choice.get("finish_reason") or "UNKNOWN"),
            )
        except (KeyError, IndexError, TypeError) as exc:
            raise PermanentProviderError("unexpected chat response shape") from exc

    async def embed(self, texts: Sequence[str]) -> EmbedResult:
        vectors: list[tuple[float, ...]] = []
        tokens = 0
        for start in range(0, len(texts), self._batch):
            batch = list(texts[start : start + self._batch])
            data = await self._post(
                "/embeddings",
                {"model": self._embed_model, "input": batch, "dimensions": self._dims},
            )
            try:
                items = sorted(data["data"], key=lambda item: item.get("index", 0))
                batch_vectors = [list(map(float, item["embedding"])) for item in items]
            except (KeyError, TypeError, ValueError) as exc:
                raise PermanentProviderError("unexpected embeddings response shape") from exc
            if len(batch_vectors) != len(batch):
                raise PermanentProviderError("embedding count does not match the request")
            for values in batch_vectors:
                if len(values) != self._dims:
                    raise PermanentProviderError("embedding has an unexpected dimension")
                vectors.append(_normalise(values))
            counted = (data.get("usage") or {}).get("prompt_tokens")
            tokens += (
                int(counted) if counted is not None else sum(max(1, len(t) // 4) for t in batch)
            )
        return EmbedResult(
            vectors=tuple(vectors),
            usage=TokenUsage(input_tokens=tokens, output_tokens=0),
            model=self._embed_model,
        )

    async def _post(self, path: str, body: dict[str, Any]) -> dict[str, Any]:
        try:
            response = await self._http.post(path, json=body)
            response.raise_for_status()
            data: dict[str, Any] = response.json()
            return data
        except httpx.HTTPStatusError as exc:
            status = exc.response.status_code
            if status in _TRANSIENT_STATUS or 500 <= status < 600:
                raise TransientProviderError(f"server returned {status}", status=status) from exc
            raise PermanentProviderError(f"server returned {status}", status=status) from exc
        except (httpx.TimeoutException, httpx.TransportError) as exc:
            raise TransientProviderError(type(exc).__name__) from exc
        except ValueError as exc:  # body was not JSON
            raise PermanentProviderError("server returned a non-JSON body") from exc


def _to_wire(messages: Sequence[Message]) -> list[dict[str, Any]]:
    wire: list[dict[str, Any]] = []
    for message in messages:
        if message.role == "user":
            wire.append({"role": "user", "content": message.text})
        elif message.role == "model":
            item: dict[str, Any] = {"role": "assistant", "content": message.text or ""}
            if message.tool_calls:
                item["tool_calls"] = [
                    {
                        "id": c.id or f"call_{i}",
                        "type": "function",
                        "function": {"name": c.name, "arguments": json.dumps(c.arguments)},
                    }
                    for i, c in enumerate(message.tool_calls)
                ]
            wire.append(item)
        else:
            wire.extend(
                {
                    "role": "tool",
                    "tool_call_id": r.call_id or "",
                    "name": r.name,
                    "content": r.content,
                }
                for r in message.results
            )
    return wire


def _parse_call(raw: dict[str, Any]) -> ToolCall:
    function = raw["function"]
    arguments = function.get("arguments") or {}
    if isinstance(arguments, str):
        try:
            arguments = json.loads(arguments or "{}")
        except json.JSONDecodeError as exc:
            # Small local models often emit broken arguments. Fail closed: never run a guessed call.
            raise PermanentProviderError("tool call arguments are not valid JSON") from exc
    if not isinstance(arguments, dict):
        raise PermanentProviderError("tool call arguments are not an object")
    return ToolCall(id=raw.get("id"), name=str(function["name"]), arguments=arguments)


def _normalise(values: list[float]) -> tuple[float, ...]:
    norm = math.sqrt(sum(v * v for v in values))
    return tuple(values) if norm == 0 else tuple(v / norm for v in values)
