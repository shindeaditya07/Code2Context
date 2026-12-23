"""Shared fakes for the agent runtime tests."""

from collections.abc import Mapping
from typing import Any

from services.api.agents.toolbox import ToolOutput
from services.api.llm.types import ChatResult, ModelMessage, TokenUsage, ToolCall, ToolSpec


def calls(*items: tuple[str, dict[str, Any]]) -> ChatResult:
    """A model turn that calls tools."""
    return ChatResult(
        message=ModelMessage(
            tool_calls=tuple(
                ToolCall(id=f"c{i}", name=n, arguments=a) for i, (n, a) in enumerate(items)
            )
        ),
        usage=TokenUsage(input_tokens=10, output_tokens=5),
        model="fake-model",
        finish_reason="STOP",
    )


def say(text: str) -> ChatResult:
    return ChatResult(
        message=ModelMessage(text=text),
        usage=TokenUsage(input_tokens=10, output_tokens=5),
        model="fake-model",
        finish_reason="STOP",
    )


class ScriptedToolbox:
    """Offers named tools and answers from a script. Records every call it actually receives."""

    def __init__(self, outputs: Mapping[str, list[ToolOutput]]) -> None:
        self._outputs = {k: list(v) for k, v in outputs.items()}
        self.received: list[tuple[str, dict[str, Any]]] = []

    def specs(self) -> list[ToolSpec]:
        return [
            ToolSpec(name=n, description=f"{n} tool", parameters={"type": "object"})
            for n in self._outputs
        ]

    async def call(self, name: str, arguments: Mapping[str, Any]) -> ToolOutput:
        if name not in self._outputs:
            raise KeyError(name)
        self.received.append((name, dict(arguments)))
        return self._outputs[name].pop(0)
