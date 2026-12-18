"""Writes model_call rows (BR-OR-04, spec FR-15). Append-only: insert, never update."""

from sqlalchemy import insert
from sqlalchemy.ext.asyncio import AsyncEngine

from services.api.db import schema as t

from .recording import CallRecord


class DbCallRecorder:
    """CallRecorder over PostgreSQL. Each record is its own transaction, so a failed call is still
    recorded even when the caller's work is rolled back."""

    def __init__(self, engine: AsyncEngine) -> None:
        self._engine = engine

    async def record(self, call: CallRecord) -> None:
        async with self._engine.begin() as conn:
            await conn.execute(insert(t.model_call).values(**call.model_dump()))
