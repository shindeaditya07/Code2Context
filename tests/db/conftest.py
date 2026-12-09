"""Database tests need PostgreSQL with pgvector. CI provides it through TEST_DATABASE_URL.

Locally the tests skip with a clear reason when the variable is unset. CI sets REQUIRE_DB=1 so a
missing database fails the build instead of skipping (fail closed).
"""

import asyncio
import os
from collections.abc import Awaitable, Callable

import pytest
from alembic import command
from alembic.config import Config
from sqlalchemy.ext.asyncio import AsyncConnection, create_async_engine

DB_URL = os.environ.get("TEST_DATABASE_URL")  # noqa: SIM112 - test-only, not application config


def pytest_collection_modifyitems(items: list[pytest.Item]) -> None:
    if DB_URL:
        return
    if os.environ.get("REQUIRE_DB"):
        pytest.fail("REQUIRE_DB is set but TEST_DATABASE_URL is not", pytrace=False)
    skip = pytest.mark.skip(reason="TEST_DATABASE_URL not set (PostgreSQL with pgvector needed)")
    for item in items:
        if "tests/db" in item.nodeid.replace("\\", "/"):
            item.add_marker(skip)


@pytest.fixture(scope="session")
def alembic_cfg() -> Config:
    return Config("services/api/alembic.ini")


@pytest.fixture(scope="session")
def migrated(alembic_cfg: Config) -> None:
    """Schema at head, built from an empty database."""
    assert DB_URL
    os.environ["DATABASE_URL"] = DB_URL
    command.downgrade(alembic_cfg, "base")
    command.upgrade(alembic_cfg, "head")


def in_tx(body: Callable[[AsyncConnection], Awaitable[None]]) -> None:
    """Run body inside a transaction that is always rolled back."""
    assert DB_URL

    async def go() -> None:
        engine = create_async_engine(DB_URL)
        try:
            async with engine.connect() as conn:
                tx = await conn.begin()
                try:
                    await body(conn)
                finally:
                    await tx.rollback()
        finally:
            await engine.dispose()

    asyncio.run(go())
