"""Structured output: parse into a Pydantic model; on invalid output retry once with the field
errors (never the values), then fail the run (AGENTS.md section 5)."""

from collections.abc import Sequence
from typing import Any

from pydantic import BaseModel, ValidationError

from .errors import StructuredOutputError
from .types import ChatResult, LLMClient, Message, ModelMessage, PromptRef, ToolSpec, UserMessage


def _field_errors(exc: ValidationError) -> str:
    # loc and type only: error input values may contain target code or secrets
    lines = [
        f"- {'.'.join(str(p) for p in e['loc']) or '(root)'}: {e['type']}" for e in exc.errors()
    ]
    return "\n".join(lines)


async def chat_structured[T: BaseModel](
    client: LLMClient,
    schema: type[T],
    messages: Sequence[Message],
    *,
    system: str,
    tools: Sequence[ToolSpec] = (),
    temperature: float = 0.0,
    prompt: PromptRef | None = None,
) -> tuple[T, ChatResult]:
    """Ask for JSON matching schema. Returns the parsed model and the last ChatResult."""
    json_schema: dict[str, Any] = schema.model_json_schema()
    history = list(messages)
    last_error = ""
    for attempt in range(2):
        result = await client.chat(
            history,
            system=system,
            tools=tools,
            response_schema=json_schema,
            temperature=temperature,
            prompt=prompt,
        )
        try:
            return schema.model_validate_json(result.message.text or ""), result
        except ValidationError as exc:
            last_error = _field_errors(exc)
            if attempt == 0:
                history = [
                    *history,
                    ModelMessage(text=result.message.text, raw=result.message.raw),
                    UserMessage(
                        text="Your previous output did not match the required schema. "
                        f"Fix these fields and answer again:\n{last_error}"
                    ),
                ]
    raise StructuredOutputError(f"output did not match {schema.__name__}:\n{last_error}")
