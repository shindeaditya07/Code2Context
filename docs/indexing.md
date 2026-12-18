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
