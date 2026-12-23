"""Test-only stdio entry point for the findings-store server; configuration comes from Settings."""

from sqlalchemy.ext.asyncio import create_async_engine
from sqlalchemy.pool import NullPool

from services.api.settings import Settings
from services.mcp.findings_store import FindingsContext, create_server

if __name__ == "__main__":
    settings = Settings()
    engine = create_async_engine(settings.database_url, poolclass=NullPool)
    create_server(FindingsContext(engine, settings.snapshot_store_path)).run(transport="stdio")
