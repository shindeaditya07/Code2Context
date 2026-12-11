"""Check a local OpenAI-compatible server (Ollama etc.) against what LegacyLens needs.

Run on the machine that hosts the model, from the repo root, with LLM_BASE_URL, LLM_MODEL,
EMBED_BASE_URL and EMBED_MODEL set (see .env.example). It prints PASS/FAIL per capability and
latency. It never prints prompts, replies or keys, only shapes and timings.

    uv run python scripts/local_llm_smoke.py
"""

import asyncio
import json
import sys
import time
from collections.abc import Awaitable, Callable
from pathlib import Path

# Running a script by path puts scripts/ on sys.path, not the repo root.
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from services.api.llm.factory import _provider, is_local_url
from services.api.llm.types import LLMClient, ToolSpec, UserMessage
from services.api.settings import Settings

TOOL = ToolSpec(
    name="get_file_lines",
    description="Return lines of a file in the snapshot.",
    parameters={
        "type": "object",
        "properties": {"path": {"type": "string"}, "start": {"type": "integer"}},
        "required": ["path", "start"],
    },
)
SCHEMA = {
    "type": "object",
    "properties": {"answer": {"type": "string"}, "count": {"type": "integer"}},
    "required": ["answer", "count"],
    "additionalProperties": False,
}


async def plain(chat: LLMClient) -> str:
    result = await chat.chat([UserMessage(text="Reply with one short word.")], system="Be brief.")
    return f"{result.usage.output_tokens} output tokens"


async def structured(chat: LLMClient) -> str:
    result = await chat.chat(
        [UserMessage(text="Give answer 'ok' and count 2 as JSON.")],
        system="Reply only with JSON that matches the schema.",
        response_schema=SCHEMA,
    )
    data = json.loads(result.message.text or "")
    if set(data) != {"answer", "count"}:
        raise ValueError("JSON keys do not match the schema")
    return "valid JSON matching the schema"


async def tool_call(chat: LLMClient) -> str:
    result = await chat.chat(
        [UserMessage(text="Show me line 1 of src/Order.java using the tool.")],
        system="Use the tool when asked to read a file.",
        tools=[TOOL],
    )
    if not result.message.tool_calls:
        raise ValueError("model did not call the tool")
    return f"called {result.message.tool_calls[0].name}"


async def tool_plus_schema(chat: LLMClient) -> str:
    result = await chat.chat(
        [UserMessage(text="Show me line 1 of src/Order.java using the tool.")],
        system="Use the tool when asked to read a file.",
        tools=[TOOL],
        response_schema=SCHEMA,
    )
    if not result.message.tool_calls:
        raise ValueError("tools plus schema in one request: no tool call came back")
    return "tools + schema in one request works"


async def embeddings(embed: LLMClient, dims: int) -> str:
    result = await embed.embed(["select * from orders", "class Order {}"])
    if len(result.vectors) != 2 or len(result.vectors[0]) != dims:
        raise ValueError("unexpected embedding shape")
    return f"2 vectors of {dims} dims"


async def main() -> int:
    s = Settings()  # reads .env
    for role, url in (("LLM_BASE_URL", s.llm_base_url), ("EMBED_BASE_URL", s.embed_base_url)):
        print(f"{role} local: {is_local_url(url)}")
    chat, embed = _provider(s, "chat"), _provider(s, "embed")
    steps: list[tuple[str, Callable[[], Awaitable[str]]]] = [
        ("chat", lambda: plain(chat)),
        ("structured output", lambda: structured(chat)),
        ("tool call", lambda: tool_call(chat)),
        ("tools + schema together", lambda: tool_plus_schema(chat)),
        ("embeddings", lambda: embeddings(embed, s.embed_dimensions)),
    ]
    failed = 0
    for name, step in steps:
        started = time.perf_counter()
        try:
            detail = await step()
            status = "PASS"
        except Exception as exc:  # report the class only; messages may echo model output
            detail, status = type(exc).__name__, "FAIL"
            failed += 1
        print(f"{status:4} {name:26} {time.perf_counter() - started:6.1f}s  {detail}")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
