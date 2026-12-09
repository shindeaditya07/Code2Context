# Decisions: new dependencies

AGENTS.md section 3 requires a short reason for every new dependency.

## Phase 1.3

- **sqlalchemy[asyncio]**: SQLAlchemy 2.0 constructs with bound parameters, no raw SQL (AGENTS.md section 3). Async because the API is async (one concurrency style).
- **asyncpg**: the async PostgreSQL driver SQLAlchemy uses for `postgresql+asyncpg://` URLs.
- **alembic**: the migration tool required by AGENTS.md section 8. Run as a separate step (`make migrate`), never at API startup.
- **pgvector** (Python package): the `Vector` column type for chunk embeddings, so SQLAlchemy and Alembic know the type.
