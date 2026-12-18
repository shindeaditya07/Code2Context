import asyncio
import functools
from typing import Any


def sync(fn: Any) -> Any:
    """Run an async test body; the suite has no async pytest plugin (same style as test_llm)."""

    @functools.wraps(fn)
    def wrapper(*args: Any, **kwargs: Any) -> None:
        asyncio.run(fn(*args, **kwargs))

    return wrapper
