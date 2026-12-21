"""Internal memory tools: search_memory and get_note.

Results are returned as `search_result` content blocks (source `note:<uuid>`) so Claude
cites them natively (ADR 0002). All search results in a request must share one citations
setting, so every block here enables citations.
"""

from __future__ import annotations

import uuid
from collections import OrderedDict
from typing import Any

from sqlalchemy import select

from brainos.db.enums import RiskLevel
from brainos.db.models import Chunk, Note
from brainos.memory.search import SearchConfig, SearchHit, hybrid_search
from brainos.tools.base import Tool, ToolContext, ToolOutput

NOTE_SOURCE_PREFIX = "note:"
SEARCH_LIMIT = 8


def note_source(note_id: uuid.UUID) -> str:
    return f"{NOTE_SOURCE_PREFIX}{note_id}"


def parse_note_source(source: str) -> uuid.UUID | None:
    if not source.startswith(NOTE_SOURCE_PREFIX):
        return None
    try:
        return uuid.UUID(source[len(NOTE_SOURCE_PREFIX) :])
    except ValueError:
        return None


def _title(title: str, date: Any) -> str:
    return f"{title} ({date:%Y-%m-%d})" if date else title


def _search_result(source: str, title: str, texts: list[str]) -> dict[str, Any]:
    return {
        "type": "search_result",
        "source": source,
        "title": title,
        "content": [{"type": "text", "text": t} for t in texts if t.strip()]
        or [{"type": "text", "text": "(empty note)"}],
        "citations": {"enabled": True},
    }


def hits_to_search_results(hits: list[SearchHit]) -> list[dict[str, Any]]:
    """Group chunk hits by note (rank order); each chunk is its own citable text block."""
    grouped: OrderedDict[uuid.UUID, list[SearchHit]] = OrderedDict()
    for hit in hits:
        grouped.setdefault(hit.note_id, []).append(hit)
    results = []
    for note_id, note_hits in grouped.items():
        note_hits.sort(key=lambda h: h.ordinal)
        first = note_hits[0]
        results.append(
            _search_result(
                note_source(note_id),
                _title(first.note_title, first.note_date),
                [f"[{h.context}]\n{h.content}" for h in note_hits],
            )
        )
    return results


async def _search_memory(ctx: ToolContext, args: dict[str, Any]) -> ToolOutput:
    query = str(args.get("query", "")).strip()
    hits = await hybrid_search(
        ctx.session,
        ctx.user_id,
        query,
        ctx.embedder,
        limit=SEARCH_LIMIT,
        config=SearchConfig.from_settings(ctx.settings),
    )
    if not hits:
        return ToolOutput("No matching notes found.", summary="0 hits")
    results = hits_to_search_results(hits)
    return ToolOutput(
        results,
        summary=f"{len(hits)} chunks from {len(results)} notes",
        data={"note_ids": [r["source"] for r in results]},
    )


async def _get_note(ctx: ToolContext, args: dict[str, Any]) -> ToolOutput:
    raw = str(args.get("note_id", "")).strip()
    note_id = parse_note_source(raw) or _safe_uuid(raw)
    if note_id is None:
        return ToolOutput("That is not a valid note id.", is_error=True, summary="bad id")
    note = await ctx.session.scalar(
        select(Note).where(
            Note.id == note_id, Note.user_id == ctx.user_id, Note.deleted_at.is_(None)
        )
    )
    if note is None:
        return ToolOutput("No note with that id.", is_error=True, summary="not found")
    chunks = (
        await ctx.session.scalars(
            select(Chunk).where(Chunk.note_id == note.id).order_by(Chunk.ordinal)
        )
    ).all()
    texts = [f"[{c.context}]\n{c.content}" for c in chunks] or [note.body]
    return ToolOutput(
        [_search_result(note_source(note.id), _title(note.title, note.occurred_at), texts)],
        summary=f"note {note.id}",
    )


def _safe_uuid(value: str) -> uuid.UUID | None:
    try:
        return uuid.UUID(value)
    except ValueError:
        return None


SEARCH_MEMORY = Tool(
    name="search_memory",
    description=(
        "Search the user's saved notes (hybrid keyword + semantic search). Returns the most "
        "relevant passages, grouped by note, each with the note's title and date. Use specific "
        "terms: names, projects, topics. Run more than one search with different wording when "
        "the first doesn't answer the question."
    ),
    input_schema={
        "type": "object",
        "properties": {
            "query": {"type": "string", "description": "What to search for."},
        },
        "required": ["query"],
        "additionalProperties": False,
    },
    risk=RiskLevel.READ,
    handler=_search_memory,
)

GET_NOTE = Tool(
    name="get_note",
    description=(
        "Fetch the full text of one note by its id (the `note:<uuid>` source of a search "
        "result, or the bare uuid). Use it when a search result looks relevant but is cut off."
    ),
    input_schema={
        "type": "object",
        "properties": {
            "note_id": {"type": "string", "description": "The note id, e.g. note:<uuid>."},
        },
        "required": ["note_id"],
        "additionalProperties": False,
    },
    risk=RiskLevel.READ,
    handler=_get_note,
)


def memory_tools() -> list[Tool]:
    return [SEARCH_MEMORY, GET_NOTE]
