"""Split a markdown note into searchable chunks along its heading structure.

Each chunk carries a context string ("Note title > Section > Subsection") that is weighted
higher in keyword search and prepended to the text that gets embedded, so a chunk that says
"we chose Postgres" still knows it belongs to "Project Atlas > Decisions".
"""

from __future__ import annotations

import math
import re
from dataclasses import dataclass

_HEADING = re.compile(r"^(#{1,6})\s+(.+?)\s*#*\s*$")
_FENCE = re.compile(r"^(```|~~~)")


@dataclass(frozen=True)
class ChunkDraft:
    ordinal: int
    context: str
    content: str
    token_count: int


def estimate_tokens(text: str) -> int:
    """Cheap estimate (~4 characters per token). Good enough for sizing chunks."""
    return max(1, math.ceil(len(text) / 4))


@dataclass
class _Section:
    trail: list[str]
    lines: list[str]


def _sections(body: str) -> list[_Section]:
    sections = [_Section(trail=[], lines=[])]
    trail: list[tuple[int, str]] = []
    in_fence = False
    for line in body.splitlines():
        if _FENCE.match(line.strip()):
            in_fence = not in_fence
        heading = None if in_fence else _HEADING.match(line)
        if heading:
            level, text = len(heading.group(1)), heading.group(2).strip()
            trail = [(lvl, t) for lvl, t in trail if lvl < level] + [(level, text)]
            sections.append(_Section(trail=[t for _, t in trail], lines=[]))
        else:
            sections[-1].lines.append(line)
    return sections


def _paragraphs(lines: list[str]) -> list[str]:
    """Split on blank lines, keeping fenced code blocks whole."""
    paragraphs: list[str] = []
    current: list[str] = []
    in_fence = False
    for line in lines:
        if _FENCE.match(line.strip()):
            in_fence = not in_fence
        if not line.strip() and not in_fence:
            if current:
                paragraphs.append("\n".join(current))
                current = []
            continue
        current.append(line)
    if current:
        paragraphs.append("\n".join(current))
    return paragraphs


def _split_long(paragraph: str, max_tokens: int) -> list[str]:
    """Split an oversized paragraph on sentence boundaries, then hard-wrap if needed."""
    if estimate_tokens(paragraph) <= max_tokens:
        return [paragraph]
    sentences = re.split(r"(?<=[.!?])\s+", paragraph)
    pieces: list[str] = []
    current = ""
    for sentence in sentences:
        candidate = f"{current} {sentence}".strip()
        if current and estimate_tokens(candidate) > max_tokens:
            pieces.append(current)
            current = sentence
        else:
            current = candidate
    if current:
        pieces.append(current)
    max_chars = max_tokens * 4
    out: list[str] = []
    for piece in pieces:
        out.extend(piece[i : i + max_chars] for i in range(0, len(piece), max_chars))
    return out


def chunk_markdown(title: str, body: str, max_tokens: int = 350) -> list[ChunkDraft]:
    chunks: list[ChunkDraft] = []
    for section in _sections(body):
        trail = [t for t in section.trail if t != title]
        context = " > ".join([title, *trail])
        buffer: list[str] = []

        def flush(buffer: list[str] = buffer, context: str = context) -> None:
            if buffer:
                content = "\n\n".join(buffer)
                chunks.append(
                    ChunkDraft(
                        ordinal=len(chunks),
                        context=context,
                        content=content,
                        token_count=estimate_tokens(content),
                    )
                )
                buffer.clear()

        for paragraph in _paragraphs(section.lines):
            for piece in _split_long(paragraph, max_tokens):
                if buffer and estimate_tokens("\n\n".join([*buffer, piece])) > max_tokens:
                    flush()
                buffer.append(piece)
        flush()
    return chunks
