"""Parse a markdown note (Obsidian-style): frontmatter, title, wikilinks, tags, date."""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import UTC, date, datetime
from pathlib import PurePosixPath
from typing import Any

import yaml

_FRONTMATTER = re.compile(r"\A---\s*\n(.*?)\n---\s*(?:\n|\Z)", re.DOTALL)
_H1 = re.compile(r"^#\s+(.+?)\s*#*\s*$", re.MULTILINE)
# [[Target]], [[Target|alias]], [[Target#Heading]]; not ![[embeds]].
_WIKILINK = re.compile(r"(?<!!)\[\[([^\]|#\n]+)(?:#[^\]|\n]*)?(?:\|[^\]\n]*)?\]\]")
_INLINE_TAG = re.compile(r"(?:^|\s)#([A-Za-z][\w/-]*)")
_FENCE = re.compile(r"^(```|~~~)")


@dataclass(frozen=True)
class ParsedNote:
    title: str
    body: str  # markdown without frontmatter
    frontmatter: dict[str, Any] = field(default_factory=dict)
    occurred_at: datetime | None = None
    tags: tuple[str, ...] = ()
    aliases: tuple[str, ...] = ()
    wikilinks: tuple[str, ...] = ()


def _split_frontmatter(text: str) -> tuple[dict[str, Any], str]:
    match = _FRONTMATTER.match(text)
    if not match:
        return {}, text
    try:
        data = yaml.safe_load(match.group(1)) or {}
    except yaml.YAMLError:
        return {}, text
    if not isinstance(data, dict):
        return {}, text
    return data, text[match.end() :]


def _as_list(value: Any) -> list[str]:
    if value is None:
        return []
    if isinstance(value, str):
        return [v.strip() for v in value.split(",") if v.strip()]
    if isinstance(value, list):
        return [str(v).strip() for v in value if str(v).strip()]
    return [str(value)]


def _as_datetime(value: Any) -> datetime | None:
    if isinstance(value, datetime):
        return value if value.tzinfo else value.replace(tzinfo=UTC)
    if isinstance(value, date):
        return datetime(value.year, value.month, value.day, tzinfo=UTC)
    if isinstance(value, str):
        try:
            parsed = datetime.fromisoformat(value.strip())
        except ValueError:
            return None
        return parsed if parsed.tzinfo else parsed.replace(tzinfo=UTC)
    return None


def _outside_code(body: str) -> str:
    """Body with fenced code blocks removed, so links/tags/headings inside code are ignored."""
    lines, in_fence = [], False
    for line in body.splitlines():
        if _FENCE.match(line.strip()):
            in_fence = not in_fence
            continue
        if not in_fence:
            lines.append(line)
    return "\n".join(lines)


def clean_text(text: str) -> str:
    """Normalise line endings and whitespace without changing the markdown structure."""
    text = text.replace("\r\n", "\n").replace("\r", "\n").replace("\ufeff", "")
    lines = [line.rstrip() for line in text.split("\n")]
    cleaned = "\n".join(lines)
    cleaned = re.sub(r"\n{3,}", "\n\n", cleaned)
    return cleaned.strip() + "\n"


def first_line_title(text: str, max_chars: int = 80) -> str | None:
    """A title from the first non-empty line, for captures with no heading or file name."""
    _, body = _split_frontmatter(clean_text(text))
    for line in _outside_code(body).splitlines():
        line = re.sub(r"^[#>*\-\s]+", "", line).strip()
        if line:
            if len(line) <= max_chars:
                return line
            cut = line[:max_chars].rsplit(" ", 1)[0] or line[:max_chars]
            return cut.rstrip(" ,.;:") + "…"
    return None


def parse_markdown(text: str, path: str, fallback_title: str | None = None) -> ParsedNote:
    frontmatter, body = _split_frontmatter(clean_text(text))
    body = body.strip() + "\n"
    visible = _outside_code(body)

    title = str(frontmatter.get("title") or "").strip()
    if not title:
        h1 = _H1.search(visible)
        title = h1.group(1).strip() if h1 else (fallback_title or PurePosixPath(path).stem)

    occurred_at = _as_datetime(frontmatter.get("date") or frontmatter.get("created"))

    tags = dict.fromkeys(
        [t.lstrip("#") for t in _as_list(frontmatter.get("tags"))] + _INLINE_TAG.findall(visible)
    )
    links = dict.fromkeys(m.strip() for m in _WIKILINK.findall(visible))

    return ParsedNote(
        title=title,
        body=body,
        frontmatter=frontmatter,
        occurred_at=occurred_at,
        tags=tuple(tags),
        aliases=tuple(_as_list(frontmatter.get("aliases"))),
        wikilinks=tuple(links),
    )
