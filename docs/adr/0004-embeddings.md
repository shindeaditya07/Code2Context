# ADR 0004: Embeddings

**Status:** Accepted 2026-12-18 (Aditya). **Phase:** 2.2. **Rules:** BR-SEC-01, BR-SEC-03. **Spec:** section 12, FR-3, FR-20.

## Decision

- Dimension **768** for every embedder (OQ-4). `chunk.embedding` is `vector(768)`, and pgvector's HNSW and IVFFlat indexes accept at most 2000 dimensions, so 768 is indexable.
- **Local embedder (default for `EGRESS_MODE=none`):** `embeddinggemma` served through an OpenAI-compatible endpoint (Ollama in development), via the `openai_compat` adapter of ADR 0003. The 2026-12-11 smoke run on the owner's laptop produced 768-dimension vectors.
- **Hosted embedder:** `gemini-embedding-001`, requested at 768 dimensions by the Gemini adapter, for open-source reference systems only (BR-SEC-03).
- One code path: `Embedder` (`services/api/indexing/embedder.py`) over `LLMClient.embed`. Application code never imports a provider SDK (AGENTS.md section 5). The fake for tests is an `LLMEmbedder` over `FakeLLMClient`.
- Vectors from two different models are never mixed in one snapshot index: the model is recorded per call (BR-OR-04), and changing the embedder means re-indexing the snapshot.
- Index: per-snapshot rows (`snapshot_id` on every chunk, never shared), HNSW with cosine distance, GIN over a generated `tsvector` (`simple` config), btree on `snapshot_id`.

## Not verified

- Retrieval quality of either model on Java and SQL. `make eval-retrieval` (2.6) measures hit@5 with a target of 80%; a hashed fake proves wiring only.
- Whether the Gemini adapter's 768-dimension request and batch size of 100 behave as assumed (ADR 0003 lists these as unverified until a live call).
- HNSW behaviour under a `snapshot_id` filter on the pgvector version in `docker-compose.yml` (`pgvector/pgvector:pg16`, tag not pinned to a version). A filtered ANN query can return fewer than k rows. 2.3 sidesteps it with an exact scan inside the snapshot, so the HNSW index is built but not used by search yet; whether to drop it or use it for large snapshots is open.
- Embedding model input limits: chunks are capped at 200 lines, but a 200-line chunk may exceed a small model's context.

## Consequences

- Masking runs before embedding and before storage. An unmasked secret never reaches an embedder, a stored chunk or a log (BR-SEC-01).
- `content_hash` stays the hash of the unmasked range, so evidence verification (V7) is independent of the index.
