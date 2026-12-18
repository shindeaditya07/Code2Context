# Decisions: new dependencies

AGENTS.md section 3 requires a short reason for every new dependency.

## Phase 1.3

- **sqlalchemy[asyncio]**: SQLAlchemy 2.0 constructs with bound parameters, no raw SQL (AGENTS.md section 3). Async because the API is async (one concurrency style).
- **asyncpg**: the async PostgreSQL driver SQLAlchemy uses for `postgresql+asyncpg://` URLs.
- **alembic**: the migration tool required by AGENTS.md section 8. Run as a separate step (`make migrate`), never at API startup.
- **pgvector** (Python package): the `Vector` column type for chunk embeddings, so SQLAlchemy and Alembic know the type.

## Phase 1.6

- **google-genai**: the official Gemini SDK, used only in `services/api/llm/gemini.py` behind the `LLMClient` interface (ADR 0003). Chosen over hand-written REST because the Gemini 3 function-calling shapes and thought signatures are handled by the SDK and the REST shapes were not confirmed in the documentation read.
- **httpx** (now a runtime dependency): the adapter catches its timeout and transport errors to classify them as transient. It is already installed as a dependency of the SDK and was a dev dependency for the test client.

## 2026-12-11: no new dependency for the local provider

`openai_compat` uses `httpx`, already added with the LLM layer. No OpenAI SDK is installed: the adapter needs two endpoints and an SDK would add a provider import outside `services/api/llm/`.

## Phase 2.1

- **tree-sitter** and **tree-sitter-java**: the parser and Java grammar the spec names for symbol-level chunks (`spec.md` section 7). Used only in `services/api/indexing/chunker.py`. Pre-built wheels, no compiler needed on Windows.
- **sqlglot**: the DDL parser the spec names for chunking and, later, the `schema` server (2.5). Used here to split statements and name the table in a `CREATE` or `ALTER`.

## Phase 2.4

- **mcp** (pinned `<2`): the official Python MCP SDK for the `code-index` server (contract section 1 imports `FastMCP` from `mcp.server.fastmcp`). mcp 2.x renamed it to `MCPServer`; the pin keeps the code and the contract document consistent. Lift it when the contract is updated.
- **regex**: used only by `grep_code`. The standard `re` cannot be interrupted, so one pathological pattern could stall the server (BR-OR-05 spirit, AGENTS.md section 4.1 "explicit timeout"). `regex` takes a per-call timeout, which is enforced at 0.25 s.
- **types-regex** (dev): type stubs so `mypy --strict` stays clean.
