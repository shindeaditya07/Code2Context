import asyncio
import os

import pytest
from alembic import command
from alembic.autogenerate import compare_metadata
from alembic.config import Config
from alembic.migration import MigrationContext
from sqlalchemy import text
from sqlalchemy.ext.asyncio import create_async_engine

from services.api.db.schema import metadata

DB_URL = os.environ.get("TEST_DATABASE_URL", "")


def _diff() -> list[object]:
    async def go() -> list[object]:
        engine = create_async_engine(DB_URL)
        try:
            async with engine.connect() as conn:
                return await conn.run_sync(
                    lambda c: compare_metadata(
                        MigrationContext.configure(c, opts={"compare_type": True}), metadata
                    )
                )
        finally:
            await engine.dispose()

    return asyncio.run(go())


def test_migration_matches_schema(migrated: None) -> None:
    assert _diff() == []


def test_downgrade_then_upgrade_is_clean(migrated: None, alembic_cfg: Config) -> None:
    command.downgrade(alembic_cfg, "-1")
    command.upgrade(alembic_cfg, "head")
    assert _diff() == []


def test_pgvector_extension_present(migrated: None) -> None:
    async def go() -> str | None:
        engine = create_async_engine(DB_URL)
        try:
            async with engine.connect() as conn:
                row = await conn.execute(
                    text("SELECT extname FROM pg_extension WHERE extname='vector'")
                )
                return row.scalar()
        finally:
            await engine.dispose()

    assert asyncio.run(go()) == "vector"


@pytest.mark.parametrize("table", ["file", "chunk", "run", "finding", "jobs"])
def test_every_table_carries_project_id(table: str) -> None:
    assert "project_id" in metadata.tables[table].c
