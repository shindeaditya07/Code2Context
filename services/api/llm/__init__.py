"""The LLM layer: one LLMClient interface, swappable providers (AGENTS.md section 5)."""

from .fake import FakeLLMClient
from .structured import chat_structured
from .types import ChatResult, EmbedResult, LLMClient, Message, ToolSpec

__all__ = [
    "ChatResult",
    "EmbedResult",
    "FakeLLMClient",
    "LLMClient",
    "Message",
    "ToolSpec",
    "chat_structured",
]
