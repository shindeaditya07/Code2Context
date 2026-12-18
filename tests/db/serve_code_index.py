"""Test-only stdio entry point: the real code-index server with a fake embedder.

Configuration comes from Settings (DATABASE_URL, SNAPSHOT_STORE_PATH), like the production
entry point in services/mcp/code_index.py. Only the embedder is replaced.
"""

import uuid
from typing import Any

from sqlalchemy.ext.asyncio import create_async_engine
from sqlalchemy.pool import NullPool

from services.api.indexing import LLMEmbedder
from services.api.llm.fake import FakeLLMClient
from services.api.settings import Settings
from services.mcp.code_index import CodeIndexContext, create_server


def embedder_for(project_id: uuid.UUID, agent_run_id: uuid.UUID) -> Any:
    return LLMEmbedder(FakeLLMClient(embed_dimensions=768), model="fake", dimensions=768)


if __name__ == "__main__":
    settings = Settings()
    engine = create_async_engine(settings.database_url, poolclass=NullPool)
    create_server(CodeIndexContext(engine, settings.snapshot_store_path, embedder_for)).run(
        transport="stdio"
    )
