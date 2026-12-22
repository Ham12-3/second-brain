"""Chunk enrichment for keyword search (contextual retrieval, ADR 0006).

Without embeddings, keyword search misses paraphrases. At import, FAST_MODEL writes for each
chunk a one-sentence context and a handful of likely search terms; these are indexed at
weight C alongside the chunk text. They are never shown to the agent as note content.
"""

from __future__ import annotations

import json
import logging
import time
from collections.abc import Sequence
from typing import Any, Protocol

from anthropic import AsyncAnthropic

from brainos.agent import usage_meter
from brainos.agent.prompts import load_prompt
from brainos.ingest.chunking import ChunkDraft

log = logging.getLogger(__name__)

MAX_NOTE_CHARS = 24_000
CHUNKS_PER_CALL = 30
MAX_TERMS = 24
MAX_TERM_CHARS = 60
MAX_CONTEXT_CHARS = 400

SCHEMA: dict[str, Any] = {
    "type": "object",
    "properties": {
        "chunks": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "ordinal": {"type": "integer"},
                    "context": {"type": "string"},
                    "terms": {"type": "array", "items": {"type": "string"}},
                },
                "required": ["ordinal", "context", "terms"],
                "additionalProperties": False,
            },
        }
    },
    "required": ["chunks"],
    "additionalProperties": False,
}


class Enricher(Protocol):
    async def enrich(self, title: str, body: str, chunks: Sequence[ChunkDraft]) -> dict[int, str]:
        """Map chunk ordinal -> enrichment text. Missing ordinals get no enrichment."""
        ...


class NoEnricher:
    async def enrich(self, title: str, body: str, chunks: Sequence[ChunkDraft]) -> dict[int, str]:
        return {}


# Only the terms are indexed. Indexing the context sentence too made no measurable
# difference in evals and repeats the passage's own words (2026-12-21, ADR 0006).
INDEX_CONTEXT = False


def format_enrichment(context: str, terms: Sequence[str]) -> str:
    clean_terms = list(dict.fromkeys(t.strip()[:MAX_TERM_CHARS] for t in terms if t and t.strip()))[
        :MAX_TERMS
    ]
    context = " ".join(context.split())[:MAX_CONTEXT_CHARS] if INDEX_CONTEXT else ""
    return "\n".join(part for part in (context, ", ".join(clean_terms)) if part)


def parse_response(raw: str, ordinals: set[int]) -> dict[int, str]:
    data = json.loads(raw)
    out: dict[int, str] = {}
    for entry in data.get("chunks", []):
        ordinal = entry.get("ordinal")
        if isinstance(ordinal, int) and ordinal in ordinals and ordinal not in out:
            text = format_enrichment(str(entry.get("context", "")), entry.get("terms") or [])
            if text:
                out[ordinal] = text
    return out


class ClaudeEnricher:
    def __init__(self, client: AsyncAnthropic, model: str) -> None:
        self._client = client
        self._model = model
        self._prompt = load_prompt("enrich")

    async def enrich(self, title: str, body: str, chunks: Sequence[ChunkDraft]) -> dict[int, str]:
        result: dict[int, str] = {}
        for start in range(0, len(chunks), CHUNKS_PER_CALL):
            batch = chunks[start : start + CHUNKS_PER_CALL]
            try:
                result.update(await self._enrich_batch(title, body, batch))
            except Exception:
                # Enrichment improves recall but is not essential: index the chunk without it.
                log.warning("chunk enrichment failed for %r; indexing without it", title)
        return result

    async def _enrich_batch(
        self, title: str, body: str, chunks: Sequence[ChunkDraft]
    ) -> dict[int, str]:
        passages = "\n\n".join(
            f'<passage number="{c.ordinal}" section="{c.context}">\n{c.content}\n</passage>'
            for c in chunks
        )
        started = time.monotonic()
        response = await self._client.messages.create(
            model=self._model,
            max_tokens=8000,
            system=[
                {"type": "text", "text": self._prompt.text, "cache_control": {"type": "ephemeral"}}
            ],
            output_config={"effort": "low", "format": {"type": "json_schema", "schema": SCHEMA}},
            messages=[
                {
                    "role": "user",
                    "content": (
                        f"<note_title>{title}</note_title>\n"
                        f"<note>\n{body[:MAX_NOTE_CHARS]}\n</note>\n\n"
                        f"<passages>\n{passages}\n</passages>"
                    ),
                }
            ],
        )
        usage_meter.record("enrich", response, started, self._prompt.id)
        if response.stop_reason in ("refusal", "max_tokens"):
            return {}
        raw = "".join(b.text for b in response.content if b.type == "text")
        return parse_response(raw, {c.ordinal for c in chunks})
