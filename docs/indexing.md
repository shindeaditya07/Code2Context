# Indexing

**Status:** 2.1 chunking, 2.2 embeddings and index, 2.3 hybrid search. The MCP servers (2.4, 2.5) are not built. Spec: `spec.md` section 7, FR-3.

## Chunking (`services/api/indexing/chunker.py`)

`chunk_file(path, text, language)` is a pure function. A chunk is a 1-based inclusive line range of the file; its text is exactly those lines joined with LF, and its hash is `evidence.hash_range` of that range, so re-reading the range reproduces the chunk (data-contract Chunk).

| File | Chunks |
|---|---|
| Java | One `class` chunk per type (header and fields, up to the first method, constructor or nested type), one `method` chunk per method or constructor, nested types recursively. Symbol is `Outer.Inner.method`. Adjacent javadoc and comments are included. |
| SQL | One `sql_object` chunk per `CREATE` or `ALTER` statement (symbol is the table name). Other statements, such as `INSERT`, and statements that do not parse become `window` chunks. |
| Anything else | `window` chunks of 60 lines with 10 lines of overlap. |

A method or class header over 200 lines is split into windows that keep its symbol. A Java file with a syntax error, or with no type, is windowed whole, so coverage never shrinks silently.

## Known limits

- Closing braces of types are not covered by any chunk.
- SQL is parsed with sqlglot's default dialect. Vendor-specific DDL that does not parse becomes windows, not an error.
- For `CREATE INDEX`, the symbol is the table, not the index name.
- Chunk text is unmasked here. Masking (BR-SEC-01) is applied before storage and embedding, in 2.2.

## Embeddings and the index (2.2, ADR 0004)

- `Embedder` is the interface; `LLMEmbedder` implements it over `LLMClient.embed`, so local (`openai_compat`) versus hosted (Gemini) is configuration only. It checks the vector count, the dimension (768) and finite values, and raises `EmbeddingError` otherwise: no partial or padded vectors. The test fake is an `LLMEmbedder` over `FakeLLMClient`.
- `build_chunks` reads each analysed file from the read-only store, decodes it with the stored `File.encoding`, refuses a file whose recomputed hash differs from the manifest, chunks it, masks each chunk, and only then embeds the masked text. Any failure stops the build; there is no partial index.
- `content_hash` is of the unmasked line range, so evidence still verifies; `text` is masked. They differ in content only where a secret was masked.
- `replace_chunks` replaces one snapshot's chunks inside the caller's transaction; `record_masking` stores counts by type, never values.
- Search columns (migration `0004`): a generated `tsv` (full-text, `simple` config), a GIN index on it, an HNSW cosine index on the embedding, and a btree on `snapshot_id`.
- Full-text normalisation: camel case, `.` and `_` are split into words before indexing. Without it Postgres keeps `OrderService.cancel` as one token and a search for `cancel` finds nothing (found by a test). The 2.3 query side must apply the same normalisation to the query text.
- An HNSW index is global, so a query filtered to one snapshot can return fewer than k rows when other snapshots hold the nearest neighbours. Search therefore does an exact scan inside the snapshot (see 2.3). The HNSW index exists but search does not use it yet.

## Hybrid search (2.3, `services/api/indexing/search.py`)

`hybrid_search(conn, embedder, snapshot_id, query, limit=10)` returns `SearchHit`s: chunk id, file, line range, kind, symbol, the already-masked chunk text, a fused score and `matched_by` (`keyword`, `vector` or `both`). Never whole files.

- **Keyword ranker:** the query is split like the index (camel case, `.`, `_`), lower-cased, stripped of a short English stop list, and OR-ed into a `to_tsquery('simple', ...)`; chunks are ranked by `ts_rank_cd`. A query of only stop words skips this ranker.
- **Vector ranker:** the query is masked (BR-SEC-01), embedded, and ranked by cosine distance with an **exact scan inside the snapshot**. Adding `0.0` to the distance keeps the planner off the global HNSW index, which can return too few rows under a `snapshot_id` filter. A test with a crowded neighbouring snapshot covers this. The cost is a scan of one snapshot's chunks per query; revisit if a large snapshot makes it slow.
- **Fusion:** reciprocal rank fusion, `score = sum 1 / (60 + rank)`, over up to 50 candidates per ranker. Ties keep ranker order, so results are deterministic.
- **Scope:** every query filters on `snapshot_id`; a chunk of another snapshot is never returned.

Known limits: the stop list is English only; the OR query can return many weak keyword matches for a long question (RRF damps this); retrieval quality is not measured until 2.6.

## `code-index` MCP server (2.4, `services/mcp/code_index.py`)

Five read-only tools over stdio: `list_files`, `search_code`, `get_file`, `get_symbol`, `grep_code` (contract section 2). `search_code` uses `hybrid_search`, now scoped by `path_prefix` and `language` before ranking.

- **Errors:** every error is a tool result with `isError` whose text starts with the code. Tools return `CallToolResult` directly, because FastMCP otherwise prefixes its own wording ("Error executing tool ...") and the contract requires the code first. The code list is extended with `E_UNAVAILABLE` (unexpected failure; the message is fixed and carries no internal detail, the class is logged). This extends contract section 1 and should be added there.
- **Masking is last:** every string in a result is masked (BR-SEC-01) and the whole result is capped at 200,000 characters (`E_LIMIT`). `get_file`'s `content_hash` is of the unmasked range (`evidence.hash_range`), so it verifies as evidence while the returned text is masked.
- **Coverage:** every call writes a `tool_call_log` row (tool, run, result counts, error code). A query embedding writes a `model_call` row through `DbCallRecorder`.
- **Limits:** `get_file` 400 lines, `search_code` k 1 to 20, list/grep default 50 and maximum 200, grep pattern 200 characters, grep per-call timeout 0.25 s (`E_LIMIT`). An invalid regular expression is matched as plain text and the result says `mode: "literal"`.
- **Paths:** validated against the snapshot root; an excluded or unknown file is `E_NOT_FOUND`, so a probe reveals nothing about excluded content.
- **Not yet done:** the orchestrator wrapper that hides `snapshot_id` and `agent_run_id` from the model (Phase 3); `make mcp-inspect` is added when the second server exists (2.5).

## DDL extractor and the `schema` MCP server (2.5)

`services/api/indexing/ddl.py` is the one deterministic DDL extractor. It is pure: `extract_schema([(path, text)])` returns tables (columns, type, nullability, primary key, foreign keys, line range), other objects (view, procedure, trigger, index, sequence) and a list of statements it could not read. `relationships(model, include_implied)` derives declared and implied relationships. Validator check V11 (Phase 3) calls the same functions, so "declared" has one meaning (OQ-11, business rules 7.7).

- **Declared** means written in DDL: a table-level or inline `FOREIGN KEY`/`REFERENCES`, or `ALTER TABLE ... ADD ... FOREIGN KEY`. A reference that omits the target columns is resolved to the target's primary key.
- **Implied** (naming only, always `declared: false`, with its `basis`): a column named like a single-column primary key of another table and ending in `id`, `key` or `code` (so a shared `name` or `status` column implies nothing), or `<table>_id` / `<table>id` against a primary key called `id`. A bare `id` primary key never implies anything on its own, because every table has one.
- **Fail closed:** a `CREATE`/`ALTER TABLE` statement the parser cannot read is returned in `unreadable` (and in each tool result as `unreadable_statements`). V11 must treat that as `E_CHECK_UNAVAILABLE`, not as "no foreign key". An unreadable SQL file fails the whole tool call with `E_UNAVAILABLE`.
- **Statement splitting** is shared with the chunker (`indexing/sqlsplit.py`), one implementation for both.

The `schema` server (`services/mcp/schema.py`) has `list_tables`, `get_table`, `list_relationships` and `list_objects`. It reads only the snapshot's non-excluded SQL files, returns schema only (no row data; an `INSERT` in a SQL file is ignored and a test checks that its values never appear), masks every result last and logs the ranges it covered. `get_table`'s `content_hash` is of the table statement's exact range, so it can be cited as evidence. A table defined in two files is reported in `also_defined_in`, never merged. `list_objects` takes `kind` as plain text and returns `E_INVALID_RANGE` for an unknown kind, so the error is coded. Both servers share `services/mcp/runtime.py` (scope, logging, error mapping, result shaping).

Known limits (verified, not guessed): sqlglot's default dialect is used, so vendor-only syntax can land in `unreadable`; sqlglot is lenient and accepted `create table t (a int,, b)` without error, so a malformed but parseable statement can yield a wrong column list; a procedure or trigger body that contains semicolons is split and only its first statement is recognised (name and start line are right, the end line is not); routines of kind `function` are listed as `procedure`; there is no cross-schema (`schema.table`) disambiguation. `make mcp-inspect SERVER=<name>` is added but not run here.

## Regression found by the first real run (2.6)

Chunking the real jpetstore-6 checkout failed on `LICENSE`: a file ending with a blank line made the last window raise `line range outside 1-N`, because the chunker joined its lines and `hash_range` split them again, dropping the trailing blank line. The synthetic fixtures never ended that way. Fix: `evidence.hash_line_range` hashes already split lines (same semantics as `hash_range`, still the only place a content hash is computed), and a test covers files ending in one, two and three blank lines. Any snapshot indexed before this fix with a file ending in a blank line would have failed to index, not produced wrong hashes.
