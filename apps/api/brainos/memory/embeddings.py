"""Embedding providers behind one interface (ADR 0004)."""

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


class OpenAIEmbedder:
    """OpenAI embeddings (default `text-embedding-3-small`, 1536 dims)."""

    batch_size = 256

    def __init__(self, api_key: str, model: str, dimensions: int) -> None:
        from openai import AsyncOpenAI

        self._client = AsyncOpenAI(api_key=api_key)
        self.model = model
        self.dimensions = dimensions

    async def embed(self, texts: Sequence[str]) -> list[list[float]]:
        vectors: list[list[float]] = []
        for start in range(0, len(texts), self.batch_size):
            batch = [t.replace("\n", " ") or " " for t in texts[start : start + self.batch_size]]
            response = await self._client.embeddings.create(
                model=self.model, input=batch, dimensions=self.dimensions
            )
            vectors.extend(d.embedding for d in sorted(response.data, key=lambda d: d.index))
        return vectors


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


def get_embedder(settings: Settings) -> Embedder:
    if settings.embedding_provider == "fake":
        return FakeEmbedder(settings.embedding_dimensions)
    if settings.openai_api_key is None:
        raise RuntimeError(
            "EMBEDDING_PROVIDER=openai needs OPENAI_API_KEY. "
            "Set the key, or EMBEDDING_PROVIDER=fake for keyless development."
        )
    return OpenAIEmbedder(
        settings.openai_api_key.get_secret_value(),
        settings.embedding_model,
        settings.embedding_dimensions,
    )


def embedding_text(context: str, content: str) -> str:
    """What gets embedded for a chunk: its heading trail plus its text."""
    return f"{context}\n\n{content}" if context else content
