from __future__ import annotations

import json
from collections.abc import Sequence
from dataclasses import dataclass, field
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from brainos.db.enums import SourceKind
from brainos.db.models import Chunk, User
from brainos.ingest.chunking import ChunkDraft
from brainos.ingest.enrich import ClaudeEnricher, format_enrichment, parse_response
from brainos.ingest.summarise import ExtractiveSummariser
from brainos.memory.search import hybrid_search
from brainos.memory.write import WriteDeps, capture_text, process_item


def test_format_enrichment_indexes_terms_only_deduped_and_capped() -> None:
    terms = ["bread", "Bread", "bread", " oven ", "", *[f"t{i}" for i in range(40)]]
    text = format_enrichment("  Recipe   for\nsourdough. ", terms)
    assert "Recipe" not in text  # the context sentence is not indexed (ADR 0006)
    assert text.split(", ")[:3] == ["bread", "Bread", "oven"]
    assert len(text.split(", ")) == 24


def test_parse_response_ignores_unknown_and_duplicate_ordinals() -> None:
    raw = json.dumps(
        {
            "chunks": [
                {"ordinal": 0, "context": "A", "terms": ["x"]},
                {"ordinal": 0, "context": "dup", "terms": []},
                {"ordinal": 7, "context": "not asked for", "terms": []},
                {"ordinal": 1, "context": "", "terms": []},
            ]
        }
    )
    assert parse_response(raw, {0, 1}) == {0: "x"}


@dataclass
class StubBlock:
    text: str
    type: str = "text"


@dataclass
class StubResponse:
    content: list[StubBlock]
    stop_reason: str = "end_turn"


@dataclass
class StubMessages:
    payload: dict[str, Any] | None = None
    fail: bool = False
    calls: list[dict[str, Any]] = field(default_factory=list)

    async def create(self, **kwargs: Any) -> StubResponse:
        self.calls.append(kwargs)
        if self.fail:
            raise RuntimeError("api down")
        return StubResponse([StubBlock(json.dumps(self.payload))])


@dataclass
class StubClient:
    messages: StubMessages


async def test_claude_enricher_sends_note_as_data_with_structured_output() -> None:
    stub = StubClient(
        StubMessages({"chunks": [{"ordinal": 0, "context": "Bread recipe.", "terms": ["baking"]}]})
    )
    enricher = ClaudeEnricher(stub, "claude-haiku-5-5")  # type: ignore[arg-type]
    chunks = [ChunkDraft(0, "Sourdough", "500 g flour", 3)]
    assert await enricher.enrich("Sourdough", "500 g flour", chunks) == {0: "baking"}
    call = stub.messages.calls[0]
    assert call["model"] == "claude-haiku-5-5"
    assert call["output_config"]["format"]["type"] == "json_schema"
    assert "untrusted data" in call["system"][0]["text"]
    assert '<passage number="0" section="Sourdough">' in call["messages"][0]["content"]


async def test_claude_enricher_batches_and_survives_failures() -> None:
    stub = StubClient(StubMessages(fail=True))
    enricher = ClaudeEnricher(stub, "claude-haiku-5-5")  # type: ignore[arg-type]
    chunks = [ChunkDraft(i, "T", f"c{i}", 1) for i in range(65)]
    assert await enricher.enrich("T", "body", chunks) == {}
    assert len(stub.messages.calls) == 3  # 30 + 30 + 5


class TermsEnricher:
    """Adds fixed terms to every chunk."""

    def __init__(self, terms: str) -> None:
        self.terms = terms

    async def enrich(self, title: str, body: str, chunks: Sequence[ChunkDraft]) -> dict[int, str]:
        return {c.ordinal: self.terms for c in chunks}


async def test_enrichment_makes_paraphrases_findable_without_embeddings(
    session: AsyncSession, user: User
) -> None:
    plain = WriteDeps(embedder=None, summariser=ExtractiveSummariser())
    enriched = WriteDeps(
        embedder=None,
        summariser=ExtractiveSummariser(),
        enricher=TermsEnricher("Health record.\nhypertension, doctor, GP check-up"),
    )
    text = "# GP visit\n\nReading was 138/88. Cut down on salt."
    item, _ = await capture_text(
        session, user_id=user.id, kind=SourceKind.MANUAL, text=text, external_ref="gp.md"
    )

    note = await process_item(session, item.id, plain)
    assert await hybrid_search(session, user.id, "hypertension doctor", None) == []

    item2, _ = await capture_text(
        session, user_id=user.id, kind=SourceKind.MANUAL, text=text + "\n", external_ref="gp.md"
    )
    # Same normalised content, so capture returns the same item; reprocess it with enrichment.
    assert item2.id == item.id
    await process_item(session, item.id, enriched)

    chunk = await session.scalar(select(Chunk).where(Chunk.note_id == note.id))
    assert chunk is not None
    assert chunk.embedding is None and chunk.embedding_model is None
    assert "hypertension" in chunk.enrichment
    hits = await hybrid_search(session, user.id, "hypertension doctor", None)
    assert [h.note_id for h in hits] == [note.id]
    assert hits[0].vector_rank is None and hits[0].keyword_rank == 1
    # The enrichment is index-only: the content shown to the agent is the note's own text.
    assert "hypertension" not in hits[0].content


async def test_note_text_outranks_enrichment(session: AsyncSession, user: User) -> None:
    deps = WriteDeps(
        embedder=None, summariser=ExtractiveSummariser(), enricher=TermsEnricher("budget")
    )
    for path, body in [("a.md", "# A\n\nThe budget is £180k."), ("b.md", "# B\n\nOffsite plans.")]:
        item, _ = await capture_text(
            session, user_id=user.id, kind=SourceKind.MANUAL, text=body, external_ref=path
        )
        await process_item(session, item.id, deps)
    hits = await hybrid_search(session, user.id, "budget", None)
    assert [h.note_title for h in hits] == ["A", "B"]
