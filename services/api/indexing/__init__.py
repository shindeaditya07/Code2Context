"""Chunking, embeddings and search (Phase 2)."""

from .build import IndexBuild, build_chunks
from .chunker import ChunkDraft, chunk_file
from .embedder import Embedder, LLMEmbedder
from .errors import EmbeddingError, IndexingError, SourceReadError
from .search import SearchHit, hybrid_search, keyword_terms, rrf_fuse

__all__ = [
    "ChunkDraft",
    "Embedder",
    "EmbeddingError",
    "IndexBuild",
    "IndexingError",
    "LLMEmbedder",
    "SearchHit",
    "SourceReadError",
    "build_chunks",
    "chunk_file",
    "hybrid_search",
    "keyword_terms",
    "rrf_fuse",
]
