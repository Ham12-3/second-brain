from __future__ import annotations

from datetime import UTC, datetime

from brainos.ingest.chunking import chunk_markdown, estimate_tokens
from brainos.ingest.markdown import clean_text, first_line_title, parse_markdown

NOTE = """---
title: Project Atlas
date: 2026-03-02
tags: [work, infra]
aliases: Atlas
---

# Ignored H1 because frontmatter has a title

Kick-off with [[Priya Shah]] and [[Ben Okafor|Ben]]. See [[Atlas Roadmap#Q2]].
![[diagram.png]] is an embed, not a link. #decision

```python
# not a heading
x = "[[Not A Link]]"
```
"""


def test_frontmatter_title_date_tags_aliases() -> None:
    note = parse_markdown(NOTE, "projects/atlas.md")
    assert note.title == "Project Atlas"
    assert note.occurred_at == datetime(2026, 3, 2, tzinfo=UTC)
    assert note.tags == ("work", "infra", "decision")
    assert note.aliases == ("Atlas",)
    assert not note.body.startswith("---")


def test_wikilinks_strip_alias_and_heading_and_skip_embeds_and_code() -> None:
    note = parse_markdown(NOTE, "projects/atlas.md")
    assert note.wikilinks == ("Priya Shah", "Ben Okafor", "Atlas Roadmap")


def test_title_falls_back_to_h1_then_filename() -> None:
    assert parse_markdown("# Weekly sync\n\nnotes", "a/b.md").title == "Weekly sync"
    assert parse_markdown("just text", "inbox/2026-01-05 call notes.md").title == (
        "2026-01-05 call notes"
    )


def test_bad_frontmatter_is_kept_as_body() -> None:
    note = parse_markdown("---\n: : bad yaml [\n---\nbody", "x.md")
    assert note.frontmatter == {}
    assert "bad yaml" in note.body


def test_clean_text_normalises_whitespace() -> None:
    assert clean_text("\ufeffa  \r\n\r\n\r\n\r\nb\t \n") == "a\n\nb\n"


def test_chunks_follow_headings_with_context_trail() -> None:
    body = (
        "# Atlas\n\nIntro line.\n\n## Decisions\n\nWe chose Postgres.\n\n"
        "### Storage\n\npgvector for embeddings.\n\n## Risks\n\nBudget may slip.\n"
    )
    chunks = chunk_markdown("Atlas", body)
    assert [(c.context, c.content) for c in chunks] == [
        ("Atlas", "Intro line."),
        ("Atlas > Decisions", "We chose Postgres."),
        ("Atlas > Decisions > Storage", "pgvector for embeddings."),
        ("Atlas > Risks", "Budget may slip."),
    ]
    assert [c.ordinal for c in chunks] == [0, 1, 2, 3]


def test_headings_inside_code_fences_do_not_split() -> None:
    body = "## Setup\n\n```bash\n# install\npip install x\n```\n"
    chunks = chunk_markdown("Doc", body)
    assert len(chunks) == 1
    assert "# install" in chunks[0].content


def test_long_sections_are_split_under_the_limit() -> None:
    sentence = "This sentence is about forty characters. "
    body = "## Long\n\n" + sentence * 200
    chunks = chunk_markdown("Doc", body, max_tokens=100)
    assert len(chunks) > 5
    assert all(c.token_count <= 100 for c in chunks)
    assert all(c.context == "Doc > Long" for c in chunks)


def test_empty_body_gives_no_chunks() -> None:
    assert chunk_markdown("Empty", "\n\n") == []


def test_estimate_tokens() -> None:
    assert estimate_tokens("") == 1
    assert estimate_tokens("a" * 400) == 100


def test_first_line_title() -> None:
    assert first_line_title("Idea: build a bird box\nfor the kestrels") == "Idea: build a bird box"
    assert first_line_title("---\nsource: x\n---\n\n- buy nails") == "buy nails"
    long = "word " * 40
    title = first_line_title(long, max_chars=20)
    assert title is not None and title.endswith("…") and len(title) <= 21
    assert first_line_title("   \n\n") is None


def test_fallback_title_is_used_before_the_path() -> None:
    note = parse_markdown("just text", "telegram:1:2", fallback_title="Just text")
    assert note.title == "Just text"
