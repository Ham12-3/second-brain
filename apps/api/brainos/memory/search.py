"""The read path: hybrid search over note chunks.

1. Keyword candidates (Postgres FTS over chunk text, headings and Claude enrichment) and,
   when an embedder is configured, vector candidates (pgvector cosine, HNSW).
2. Reciprocal rank fusion of the two lists.
3. Boosts: recency, and notes linked to entities named in the query.
4. Optional rerank (flag; no reranker implemented yet).
5. At most N chunks per note, so one long note can't crowd out the rest.
"""

from __future__ import annotations

import logging
import math
import re
import uuid
from collections import OrderedDict
from dataclasses import dataclass, replace
from datetime import UTC, datetime
from typing import Protocol

from sqlalchemy import func, select, text
from sqlalchemy.ext.asyncio import AsyncSession

from brainos.config import Settings
from brainos.db.models import Chunk, Note, NoteEntity
from brainos.memory.embeddings import Embedder

log = logging.getLogger(__name__)


@dataclass(frozen=True)
class SearchConfig:
    candidates: int = 40
    rrf_k: int = 60
    vector_weight: float = 1.0
    keyword_weight: float = 1.0
    recency_weight: float = 0.1
    recency_half_life_days: float = 180.0
    entity_boost: float = 0.2
    max_chunks_per_note: int = 2
    rerank: bool = False
    fts_weights: tuple[float, float, float, float] = (0.1, 0.2, 0.4, 1.0)  # D, C, B, A

    @classmethod
    def from_settings(cls, settings: Settings) -> SearchConfig:
        return cls(
            candidates=settings.search_candidates,
            rrf_k=settings.search_rrf_k,
            vector_weight=settings.search_vector_weight,
            keyword_weight=settings.search_keyword_weight,
            recency_weight=settings.search_recency_weight,
            recency_half_life_days=settings.search_recency_half_life_days,
            entity_boost=settings.search_entity_boost,
            max_chunks_per_note=settings.search_max_chunks_per_note,
            rerank=settings.search_rerank,
            fts_weights=settings.search_fts_weights,
        )

    def with_(self, **changes: object) -> SearchConfig:
        return replace(self, **changes)  # type: ignore[arg-type]


@dataclass(frozen=True)
class SearchHit:
    chunk_id: uuid.UUID
    note_id: uuid.UUID
    note_title: str
    source_path: str | None
    context: str
    content: str
    ordinal: int
    note_date: datetime
    score: float
    vector_rank: int | None
    keyword_rank: int | None


class Reranker(Protocol):
    async def rerank(self, query: str, hits: list[SearchHit]) -> list[SearchHit]: ...


# OR-query over the question's stemmed words. websearch_to_tsquery would AND every word,
# which is far too strict for natural-language questions; ts_rank_cd still rewards chunks
# that match more of the words.
_KEYWORD_SQL = text(
    """
    SELECT c.id, ts_rank_cd(CAST(:weights AS float4[]), c.tsv, q.query, 32) AS rank
    FROM chunks c
    JOIN notes n ON n.id = c.note_id,
    (
        SELECT to_tsquery('simple', coalesce(string_agg(quote_literal(lexeme), ' | '), ''))
            AS query
        FROM unnest(tsvector_to_array(to_tsvector('english', :query))) AS lexeme
    ) q
    WHERE c.user_id = :user_id
      AND n.deleted_at IS NULL
      AND c.tsv @@ q.query
    ORDER BY rank DESC, c.id
    LIMIT :limit
    """
)


_ENTITY_PREFILTER_SQL = text(
    """
    SELECT e.id, e.name, e.aliases
    FROM entities e
    WHERE e.user_id = :user_id
      AND e.deleted_at IS NULL
      AND (
        strpos(:q, lower(e.name)) > 0
        OR EXISTS (SELECT 1 FROM unnest(e.aliases) AS a WHERE strpos(:q, lower(a)) > 0)
      )
    """
)


async def _vector_ranks(
    session: AsyncSession, user_id: uuid.UUID, vector: list[float], limit: int
) -> dict[uuid.UUID, int]:
    distance = Chunk.embedding.cosine_distance(vector)
    rows = await session.execute(
        select(Chunk.id)
        .join(Note, Note.id == Chunk.note_id)
        .where(Chunk.user_id == user_id, Note.deleted_at.is_(None), Chunk.embedding.is_not(None))
        .order_by(distance, Chunk.id)
        .limit(limit)
    )
    return {row[0]: rank for rank, row in enumerate(rows, start=1)}


async def _keyword_ranks(
    session: AsyncSession,
    user_id: uuid.UUID,
    query: str,
    limit: int,
    weights: tuple[float, float, float, float],
) -> dict[uuid.UUID, int]:
    rows = await session.execute(
        _KEYWORD_SQL,
        {"query": query, "user_id": user_id, "limit": limit, "weights": list(weights)},
    )
    return {row[0]: rank for rank, row in enumerate(rows, start=1)}


async def entities_in_query(
    session: AsyncSession, user_id: uuid.UUID, query: str
) -> set[uuid.UUID]:
    """Entities whose name or alias appears in the query as whole words."""
    lowered = query.lower()
    # Substring prefilter in SQL; whole-word check in Python ("Al" must not match "also").
    rows = await session.execute(_ENTITY_PREFILTER_SQL, {"user_id": user_id, "q": lowered})
    found: set[uuid.UUID] = set()
    for entity_id, name, aliases in rows:
        for term in [name, *aliases]:
            if len(term) >= 2 and re.search(rf"\b{re.escape(term.lower())}\b", lowered):
                found.add(entity_id)
                break
    return found


def _recency_factor(note_date: datetime, now: datetime, config: SearchConfig) -> float:
    age_days = max(0.0, (now - note_date).total_seconds() / 86400)
    return 1.0 + config.recency_weight * math.pow(0.5, age_days / config.recency_half_life_days)


async def hybrid_search(
    session: AsyncSession,
    user_id: uuid.UUID,
    query: str,
    embedder: Embedder | None,
    *,
    limit: int = 8,
    config: SearchConfig | None = None,
    reranker: Reranker | None = None,
    now: datetime | None = None,
) -> list[SearchHit]:
    config = config or SearchConfig()
    now = now or datetime.now(UTC)
    query = query.strip()
    if not query:
        return []

    vector_ranks: dict[uuid.UUID, int] = {}
    if embedder is not None:
        [vector] = await embedder.embed([query])
        vector_ranks = await _vector_ranks(session, user_id, vector, config.candidates)
    keyword_ranks = await _keyword_ranks(
        session, user_id, query, config.candidates, config.fts_weights
    )
    candidate_ids = set(vector_ranks) | set(keyword_ranks)
    if not candidate_ids:
        return []

    note_date = func.coalesce(Note.occurred_at, Note.updated_at)
    rows = (
        await session.execute(
            select(
                Chunk.id,
                Chunk.note_id,
                Note.title,
                Note.source_path,
                Chunk.context,
                Chunk.content,
                Chunk.ordinal,
                note_date,
            )
            .join(Note, Note.id == Chunk.note_id)
            .where(Chunk.id.in_(candidate_ids))
        )
    ).all()

    boosted_notes: set[uuid.UUID] = set()
    if config.entity_boost:
        entity_ids = await entities_in_query(session, user_id, query)
        if entity_ids:
            boosted_notes = set(
                await session.scalars(
                    select(NoteEntity.note_id).where(NoteEntity.entity_id.in_(entity_ids))
                )
            )

    hits: list[SearchHit] = []
    for chunk_id, note_id, title, path, context, content, ordinal, date in rows:
        v_rank, k_rank = vector_ranks.get(chunk_id), keyword_ranks.get(chunk_id)
        score = 0.0
        if v_rank is not None:
            score += config.vector_weight / (config.rrf_k + v_rank)
        if k_rank is not None:
            score += config.keyword_weight / (config.rrf_k + k_rank)
        score *= _recency_factor(date, now, config)
        if note_id in boosted_notes:
            score *= 1.0 + config.entity_boost
        hits.append(
            SearchHit(
                chunk_id=chunk_id,
                note_id=note_id,
                note_title=title,
                source_path=path,
                context=context,
                content=content,
                ordinal=ordinal,
                note_date=date,
                score=score,
                vector_rank=v_rank,
                keyword_rank=k_rank,
            )
        )

    hits.sort(key=lambda h: (-h.score, str(h.chunk_id)))
    if config.rerank:
        if reranker is None:
            log.warning("SEARCH_RERANK is on but no reranker is configured; skipping rerank")
        else:
            hits = await reranker.rerank(query, hits)

    per_note: dict[uuid.UUID, int] = {}
    capped: list[SearchHit] = []
    for hit in hits:
        if per_note.get(hit.note_id, 0) >= config.max_chunks_per_note:
            continue
        per_note[hit.note_id] = per_note.get(hit.note_id, 0) + 1
        capped.append(hit)
        if len(capped) == limit:
            break
    return capped


def ranked_notes(hits: list[SearchHit]) -> list[uuid.UUID]:
    """Distinct note IDs in rank order (for note-level metrics like recall@k)."""
    return list(OrderedDict.fromkeys(h.note_id for h in hits))
