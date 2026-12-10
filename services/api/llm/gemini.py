"""Gemini adapter over the official google-genai SDK (ADR 0003).

The SDK is imported only here (AGENTS.md section 5). Function calling is driven by our own loop, so
the SDK's automatic function calling is disabled. The SDK handles Gemini 3 thought signatures; we
keep the model's Content object in ModelMessage.raw and replay it unchanged on the next turn.
"""

import math
from collections.abc import Sequence
from typing import Any

import httpx
from google import genai
from google.genai import errors as genai_errors
from google.genai import types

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


class GeminiClient:
    def __init__(
        self,
        *,
        api_key: str,
        model: str,
        embed_model: str,
        embed_dimensions: int,
        timeout_s: float = 120.0,
        embed_batch_size: int = 100,
        client: genai.Client | None = None,
    ) -> None:
        # The SDK's own retry is left off: ResilientLLMClient owns retries and the breaker.
        self._client = client or genai.Client(
            api_key=api_key, http_options=types.HttpOptions(timeout=int(timeout_s * 1000))
        )
        self._model = model
        self._embed_model = embed_model
        self._dims = embed_dimensions
        self._timeout_ms = int(timeout_s * 1000)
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
        config = types.GenerateContentConfig(
            system_instruction=system,
            temperature=temperature,
            automatic_function_calling=types.AutomaticFunctionCallingConfig(disable=True),
            http_options=types.HttpOptions(timeout=self._timeout_ms),
        )
        if tools:
            config.tools = [
                types.Tool(
                    function_declarations=[
                        types.FunctionDeclaration(
                            name=t.name,
                            description=t.description,
                            parameters_json_schema=t.parameters,
                        )
                        for t in tools
                    ]
                )
            ]
        if response_schema is not None:
            config.response_mime_type = "application/json"
            config.response_json_schema = response_schema
        try:
            response = await self._client.aio.models.generate_content(
                model=self._model, contents=_to_contents(messages), config=config
            )
        except Exception as exc:
            raise _map_error(exc) from exc
        return self._to_result(response)

    async def embed(self, texts: Sequence[str]) -> EmbedResult:
        vectors: list[tuple[float, ...]] = []
        tokens = 0
        config = types.EmbedContentConfig(
            output_dimensionality=self._dims,
            http_options=types.HttpOptions(timeout=self._timeout_ms),
        )
        for start in range(0, len(texts), self._batch):
            batch = list(texts[start : start + self._batch])
            try:
                response = await self._client.aio.models.embed_content(
                    model=self._embed_model, contents=batch, config=config
                )
            except Exception as exc:
                raise _map_error(exc) from exc
            embeddings = response.embeddings or []
            if len(embeddings) != len(batch):
                raise PermanentProviderError("embedding count does not match the request")
            for item in embeddings:
                values = list(item.values or [])
                if len(values) != self._dims:
                    raise PermanentProviderError("embedding has an unexpected dimension")
                vectors.append(_normalise(values))
            usage = response.usage_metadata
            counted = usage.prompt_token_count if usage else None
            tokens += counted if counted is not None else sum(max(1, len(t) // 4) for t in batch)
        return EmbedResult(
            vectors=tuple(vectors),
            usage=TokenUsage(input_tokens=tokens, output_tokens=0),
            model=self._embed_model,
        )

    def _to_result(self, response: types.GenerateContentResponse) -> ChatResult:
        feedback = response.prompt_feedback
        if feedback is not None and feedback.block_reason is not None:
            raise PermanentProviderError(f"prompt blocked: {feedback.block_reason}")
        candidates = response.candidates or []
        if not candidates or candidates[0].content is None:
            raise PermanentProviderError("the model returned no candidate")
        candidate = candidates[0]
        content = candidate.content
        assert content is not None  # noqa: S101 - checked above; narrows the type for mypy
        text_parts: list[str] = []
        calls: list[ToolCall] = []
        for part in content.parts or []:
            if part.function_call is not None:
                call = part.function_call
                calls.append(
                    ToolCall(id=call.id, name=call.name or "", arguments=dict(call.args or {}))
                )
            elif part.text and not part.thought:
                text_parts.append(part.text)
        usage = response.usage_metadata
        input_tokens = (
            ((usage.prompt_token_count or 0) + (usage.tool_use_prompt_token_count or 0))
            if usage
            else 0
        )
        # Thinking tokens are billed as output ("including thinking tokens" in the pricing page).
        output_tokens = (
            ((usage.candidates_token_count or 0) + (usage.thoughts_token_count or 0))
            if usage
            else 0
        )
        finish = candidate.finish_reason
        return ChatResult(
            message=ModelMessage(
                text="".join(text_parts) or None, tool_calls=tuple(calls), raw=content
            ),
            usage=TokenUsage(input_tokens=input_tokens, output_tokens=output_tokens),
            model=self._model,
            finish_reason=str(finish.value) if finish is not None else "UNKNOWN",
        )


def _to_contents(messages: Sequence[Message]) -> list[types.Content]:
    contents: list[types.Content] = []
    for message in messages:
        if message.role == "user":
            contents.append(types.Content(role="user", parts=[types.Part(text=message.text)]))
        elif message.role == "model":
            if isinstance(message.raw, types.Content):
                contents.append(message.raw)  # replayed unchanged: keeps thought signatures
                continue
            parts: list[types.Part] = []
            if message.text:
                parts.append(types.Part(text=message.text))
            parts.extend(
                types.Part(function_call=types.FunctionCall(id=c.id, name=c.name, args=c.arguments))
                for c in message.tool_calls
            )
            contents.append(types.Content(role="model", parts=parts))
        else:
            contents.append(
                types.Content(
                    role="user",
                    parts=[
                        types.Part(
                            function_response=types.FunctionResponse(
                                id=r.call_id, name=r.name, response={"result": r.content}
                            )
                        )
                        for r in message.results
                    ],
                )
            )
    return contents


def _normalise(values: list[float]) -> tuple[float, ...]:
    norm = math.sqrt(sum(v * v for v in values))
    return tuple(values) if norm == 0 else tuple(v / norm for v in values)


def _map_error(exc: Exception) -> Exception:
    """429, 5xx, timeouts and transport failures are transient; everything else is permanent."""
    if isinstance(exc, genai_errors.APIError):
        status = exc.code
        if status in _TRANSIENT_STATUS or 500 <= status < 600:
            return TransientProviderError(f"provider returned {status}", status=status)
        return PermanentProviderError(f"provider returned {status}", status=status)
    if isinstance(exc, httpx.TimeoutException | httpx.TransportError | TimeoutError):
        return TransientProviderError(type(exc).__name__)
    return PermanentProviderError(type(exc).__name__)
