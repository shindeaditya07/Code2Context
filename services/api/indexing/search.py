"""Hybrid search (build-plan 2.3, spec section 12): keyword plus embedding, merged by reciprocal
rank fusion, always scoped to one snapshot (a chunk is never shared across snapshots).

`rrf_fuse` and `keyword_terms` are pure. `hybrid_search` is the only function that touches the
database and the embedder. Results are line ranges with the already-masked chunk text, never whole
files (spec section 12).
"""

import re
from collections.abc import Hashable, Sequence
from dataclasses import dataclass
from typing import Literal
from uuid import UUID

from sqlalchemy import ColumnElement, Float, cast, func, literal, select
from sqlalchemy.ext.asyncio import AsyncConnection

from services.api.db import schema as t
from services.api.masking import mask_text

from .embedder import Embedder

RRF_K = 60  # the constant from the original RRF paper; larger flattens the rank differences
DEFAULT_LIMIT = 10
DEFAULT_CANDIDATES = 50  # per ranker, before fusion
MAX_LIMIT = 100

# Common English question words add noise to an OR query and carry no meaning for code search.
# 'simple' full-text config has no stop list of its own.
_STOPWORDS = frozenset(
    "a an and are as at be by do does for from how if in is it of on or that the this to "
    "was what when where which who why with".split()
)
_CAMEL = re.compile(r"([a-z0-9])([A-Z])")
_WORD = re.compile(r"[A-Za-z0-9]+")

MatchedBy = Literal["keyword", "vector", "both"]


@dataclass(frozen=True)
class SearchHit:
    chunk_id: UUID
    file_path: str
    start_line: int
    end_line: int
    kind: str
    symbol: str | None
    text: str  # masked at index time (BR-SEC-01)
    score: float
    matched_by: MatchedBy


def keyword_terms(query: str) -> list[str]:
    """Lower-case search words, split the same way the `tsv` column is (camel case, '.', '_').

    Must stay in step with `CHUNK_TSV_EXPRESSION` in `db/schema.py`, otherwise a query for
    `OrderService` would look for one token while the index holds `order` and `service`.
    Only [A-Za-z0-9] survive, so the result is safe to join into a tsquery.
    """
    words = _WORD.findall(_CAMEL.sub(r"\1 \2", query))
    seen: dict[str, None] = {}
    for w in (w.lower() for w in words):
        if w not in _STOPWORDS and w not in seen:
            seen[w] = None
    return list(seen)


def rrf_fuse[K: Hashable](
    rankings: Sequence[Sequence[K]], *, k: int = RRF_K
) -> list[tuple[K, float]]:
    """Reciprocal rank fusion: score(d) = sum over rankers of 1 / (k + rank), rank from 1.

    Deterministic: equal scores keep first-seen order (ranker order, then rank order).
    """
    scores: dict[K, float] = {}
    for ranking in rankings:
        for rank, item in enumerate(ranking, start=1):
            scores[item] = scores.get(item, 0.0) + 1.0 / (k + rank)
    return sorted(scores.items(), key=lambda kv: -kv[1])


async def hybrid_search(
    conn: AsyncConnection,
    embedder: Embedder,
    snapshot_id: str,
    query: str,
    *,
    limit: int = DEFAULT_LIMIT,
    candidates: int = DEFAULT_CANDIDATES,
    path_prefix: str | None = None,
    language: str | None = None,
) -> list[SearchHit]:
    """Top `limit` chunks of one snapshot for a natural-language or identifier query.

    `path_prefix` and `language` narrow the search before ranking, so `limit` results are still
    returned when enough chunks match, instead of filtering a top-k afterwards.
    """
    if not 1 <= limit <= MAX_LIMIT:
        raise ValueError(f"limit must be between 1 and {MAX_LIMIT}")
    if candidates < limit:
        candidates = limit
    terms = keyword_terms(query)
    scope = _scope(snapshot_id, path_prefix, language)
    keyword_ids = await _keyword_ids(conn, scope, terms, candidates) if terms else []
    # BR-SEC-01: the query is masked before it reaches an embedder, like any other model input.
    vectors = await embedder.embed([mask_text(query).text])
    vector_ids = await _vector_ids(conn, scope, vectors[0], candidates)

    fused = rrf_fuse([keyword_ids, vector_ids])[:limit]
    if not fused:
        return []
    rows = (
        await conn.execute(
            select(
                t.chunk.c.chunk_id,
                t.chunk.c.file_path,
                t.chunk.c.start_line,
                t.chunk.c.end_line,
                t.chunk.c.kind,
                t.chunk.c.symbol,
                t.chunk.c.text,
            ).where(
                t.chunk.c.snapshot_id == snapshot_id,
                t.chunk.c.chunk_id.in_([cid for cid, _ in fused]),
            )
        )
    ).all()
    by_id = {r.chunk_id: r for r in rows}
    in_keyword, in_vector = set(keyword_ids), set(vector_ids)
    hits: list[SearchHit] = []
    for cid, score in fused:
        r = by_id[cid]
        matched: MatchedBy = (
            "both"
            if cid in in_keyword and cid in in_vector
            else "keyword"
            if cid in in_keyword
            else "vector"
        )
        hits.append(
            SearchHit(
                cid, r.file_path, r.start_line, r.end_line, r.kind, r.symbol, r.text, score, matched
            )
        )
    return hits


def _scope(
    snapshot_id: str, path_prefix: str | None, language: str | None
) -> list[ColumnElement[bool]]:
    """WHERE conditions common to both rankers. Always includes the snapshot."""
    conditions: list[ColumnElement[bool]] = [t.chunk.c.snapshot_id == snapshot_id]
    if path_prefix:
        conditions.append(t.chunk.c.file_path.startswith(path_prefix, autoescape=True))
    if language:
        conditions.append(
            t.chunk.c.file_path.in_(
                select(t.file.c.path).where(
                    t.file.c.snapshot_id == snapshot_id, t.file.c.language == language
                )
            )
        )
    return conditions


async def _keyword_ids(
    conn: AsyncConnection, scope: Sequence[ColumnElement[bool]], terms: Sequence[str], limit: int
) -> list[UUID]:
    # OR of the terms: a question rarely repeats every word of the chunk. Ranking by cover density
    # puts chunks that match more, closer terms first. Terms are [a-z0-9] only (see keyword_terms)
    # and travel as a bound parameter.
    tsquery = func.to_tsquery("simple", literal(" | ".join(terms)))
    rank = func.ts_rank_cd(t.chunk.c.tsv, tsquery)
    result = await conn.execute(
        select(t.chunk.c.chunk_id)
        .where(*scope, t.chunk.c.tsv.op("@@")(tsquery))
        .order_by(rank.desc(), t.chunk.c.file_path, t.chunk.c.start_line)
        .limit(limit)
    )
    return [r[0] for r in result]


async def _vector_ids(
    conn: AsyncConnection, scope: Sequence[ColumnElement[bool]], vector: Sequence[float], limit: int
) -> list[UUID]:
    # Exact scan inside the snapshot, on purpose. Adding 0.0 stops the planner from using the global
    # HNSW index, which can return fewer than `limit` rows once a snapshot filter is applied
    # (ADR 0004). A snapshot has thousands of chunks, not millions, so an exact scan over the
    # snapshot_id index is cheap and always complete.
    distance = cast(t.chunk.c.embedding.cosine_distance(list(vector)), Float) + 0.0
    result = await conn.execute(
        select(t.chunk.c.chunk_id)
        .where(*scope, t.chunk.c.embedding.is_not(None))
        .order_by(distance, t.chunk.c.file_path, t.chunk.c.start_line)
        .limit(limit)
    )
    return [r[0] for r in result]
