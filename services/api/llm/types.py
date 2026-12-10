"""Provider-neutral message and result types for the LLMClient interface (AGENTS.md section 5)."""

from collections.abc import Sequence
from typing import Annotated, Any, Literal, Protocol

from pydantic import BaseModel, ConfigDict, Field


class _Model(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True, arbitrary_types_allowed=True)


class ToolSpec(_Model):
    """A tool the model may call. parameters is a JSON Schema object."""

    name: str = Field(min_length=1)
    description: str = Field(min_length=1)
    parameters: dict[str, Any]


class ToolCall(_Model):
    id: str | None
    name: str
    arguments: dict[str, Any]


class ToolResult(_Model):
    call_id: str | None
    name: str
    content: str  # already masked and wrapped in a data block by the caller (AGENTS.md section 5)


class UserMessage(_Model):
    role: Literal["user"] = "user"
    text: str


class ModelMessage(_Model):
    role: Literal["model"] = "model"
    text: str | None = None
    tool_calls: tuple[ToolCall, ...] = ()
    # Opaque provider payload (for example Gemini thought signatures) that must be replayed
    # unchanged on the next turn. Never serialised, logged or compared.
    raw: Any = Field(default=None, exclude=True, repr=False)


class ToolResultMessage(_Model):
    role: Literal["tool"] = "tool"
    results: tuple[ToolResult, ...]


Message = Annotated[UserMessage | ModelMessage | ToolResultMessage, Field(discriminator="role")]


class TokenUsage(_Model):
    input_tokens: int = Field(ge=0)
    output_tokens: int = Field(ge=0)  # includes thinking tokens: they are billed as output


class ChatResult(_Model):
    message: ModelMessage
    usage: TokenUsage
    model: str
    finish_reason: str


class EmbedResult(_Model):
    vectors: tuple[tuple[float, ...], ...]
    usage: TokenUsage
    model: str


class PromptRef(_Model):
    """Which versioned prompt a call used (BR-OR-04)."""

    agent: str
    version: str
    hash: str


class LLMClient(Protocol):
    """The only way application code reaches a model. Providers are swappable adapters."""

    async def chat(
        self,
        messages: Sequence[Message],
        *,
        system: str,
        tools: Sequence[ToolSpec] = (),
        response_schema: dict[str, Any] | None = None,
        temperature: float = 0.0,
        prompt: PromptRef | None = None,
    ) -> ChatResult: ...

    async def embed(self, texts: Sequence[str]) -> EmbedResult: ...
