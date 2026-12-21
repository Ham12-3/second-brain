"""Embedding providers behind one interface (ADR 0004).

Off by default (ADR 0006): Anthropic has no embedding model and the stack is Anthropic-only.
The interface stays so a local open-weight model can be added later without touching search.
"""

from __future__ import annotations

import hashlib
import math
import re
from collections.abc import Sequence
from typing import Protocol

from brainos.config import Settings

_WORD = re.compile(r"[a-z0-9]+")
_STOP = frozenset(
    [
        "a",
        "an",
        "and",
        "are",
        "as",
        "at",
        "be",
        "by",
        "did",
        "do",
        "does",
        "for",
        "from",
        "had",
        "has",
        "have",
        "how",
        "i",
        "in",
        "is",
        "it",
        "of",
        "on",
        "or",
        "our",
        "the",
        "this",
        "to",
        "was",
        "we",
        "were",
        "what",
        "when",
        "where",
        "which",
        "who",
        "why",
        "will",
        "with",
        "you",
    ]
)


class Embedder(Protocol):
    model: str
    dimensions: int

    async def embed(self, texts: Sequence[str]) -> list[list[float]]: ...


class FakeEmbedder:
    """Deterministic bag-of-words hashing embedder for tests and keyless development.

    Texts that share words get similar vectors, so ranking tests are meaningful, but this is
    lexical similarity only: never use it to judge semantic retrieval quality.
    """

    model = "fake-hashing-v1"

    def __init__(self, dimensions: int) -> None:
        self.dimensions = dimensions

    def _vector(self, text: str) -> list[float]:
        vec = [0.0] * self.dimensions
        for word in _WORD.findall(text.lower()):
            if word in _STOP:
                continue
            digest = hashlib.blake2b(word.encode(), digest_size=8).digest()
            index = int.from_bytes(digest[:4], "big") % self.dimensions
            sign = 1.0 if digest[4] % 2 == 0 else -1.0
            vec[index] += sign
        norm = math.sqrt(sum(v * v for v in vec))
        if norm == 0:
            vec[0] = 1.0
            return vec
        return [v / norm for v in vec]

    async def embed(self, texts: Sequence[str]) -> list[list[float]]:
        return [self._vector(t) for t in texts]


def get_embedder(settings: Settings) -> Embedder | None:
    """None means vector search is off; search runs on (Claude-enriched) keywords alone."""
    if settings.embedding_provider == "fake":
        return FakeEmbedder(settings.embedding_dimensions)
    return None


def embedding_text(context: str, content: str) -> str:
    """What gets embedded for a chunk: its heading trail plus its text."""
    return f"{context}\n\n{content}" if context else content
