# 0002. Citations via `search_result` content blocks

Date: 2026-12-21 · Status: accepted (implemented in Phase 1)

## Context
Every answer that uses memory must cite its sources, and the eval must check citations.

## Decision
`search_memory` returns `search_result` blocks (source `note:<uuid>`, title = note title, one
text block per chunk, `citations.enabled = true`). Claude then returns structured
`search_result_location` citations on the text blocks it bases on them.

## Consequences
- Citations are data, not text conventions: the UI renders them as links, and the eval compares
  cited note IDs with expected ones without regex parsing.
- A `tool_result` containing search results may contain only search results. "No results" is
  returned as a plain text tool result instead.
- Citations are all-or-nothing per request; we always enable them.
