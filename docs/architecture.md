# Architecture

## Layers

```
 Interfaces     Next.js web app · Telegram bot · BrainOS MCP server
                  │ HTTP (SSE for streaming)   — bot and MCP server are thin API clients
 API            FastAPI (apps/api/brainos/api)
 Agent core     orchestrator loop on the Anthropic Messages API (brainos/agent)
                  ├─ sub-agents: organiser, researcher, brief writer (same loop, FAST_MODEL)
                  └─ tools (brainos/tools): read · write_internal · external (→ approvals)
 Memory         Postgres 16 + pgvector (brainos/memory, brainos/db)
                  semantic (entities, facts) · episodic (episodes) · procedural (preferences)
                  notes → chunks (vector + tsvector) · knowledge graph edges
 Jobs           Procrastinate workers on the same Postgres (brainos/jobs)
                  write path · morning brief · weekly review · commitment tracker
```

## Capture (Phase 2)

Web Inbox page, Telegram bot and `brainos import` all create inbox items through the API
(`/capture/text|url|file`) or directly; the API queues a `process_item` job. Links are fetched
by Claude's web fetch tool and PDFs transcribed by Claude (ADR 0007). The bot is a thin HTTP
client using `SERVICE_TOKEN` and serves one Telegram chat.

## Write path (worker; slow and careful)

1. Capture: create `sources` + `items` row (`status=inbox`). `items.content_hash` makes capture
   idempotent.
2. Parse to text (markdown, URL, PDF, audio transcript, email).
3. Clean, title, summarise (`FAST_MODEL`).
4. Classify into PARA, extract entities, facts, tasks, commitments and episodes, and link to
   existing entities (name, aliases, unique first name) before creating new ones. This is a
   separate `organise_note` job (ADR 0008); edits trigger `reindex_note`, which re-chunks and
   re-organises.
7. Chunk by heading; Claude (FAST_MODEL) writes search terms per chunk (enrichment, ADR 0006);
   store. Embeddings only if an embedder is configured (none by default).
8. Conflicting facts: both kept, newer marked `is_current`, older gets `superseded_by_id`.

Capture and processing are separate: `brainos import` captures every file (idempotent on
content hash) and either queues one `process_item` job per new item or, with `--inline`,
processes them directly. Re-importing a changed file updates the note by `source_path` and
keeps the old version in `note_revisions`. Every step is retried by the queue (3 attempts). A failed item ends `status=failed` with `error`, visible in
the Inbox page with a retry button.

## Read path (request; fast)

1. Full-text search over a generated, weighted `tsvector` (title/heading trail A, text B,
   Claude enrichment C), plus vector search (HNSW, cosine) only when an embedder is set. The keyword query ORs the
   question's stemmed words (`websearch_to_tsquery` would AND them, which misses most
   natural-language questions) and ranks with `ts_rank_cd`.
2. Merge with reciprocal rank fusion (k=60).
3. Boost by recency and by links to entities named in the question.
4. Optional rerank (flag).
5. Return chunks with note IDs. The agent receives them as `search_result` blocks, so the answer
   carries structured citations (ADR 0002).

All weights are config so the eval suite can sweep them.

## Agent loop (ADR 0001)

Hand-written loop over the Messages API: stream → run tool calls → append results → repeat until
`end_turn`. Each model call and tool call is an `agent_steps` row with tokens, cost and latency;
totals roll up into `agent_runs`. Conversation history is stored as raw content blocks in
`conversation_messages` and is append-only, so thinking blocks replay unchanged.

Prompt caching: tool definitions and the system prompt are byte-stable (no timestamps; the current
date goes in the user turn), with cache breakpoints after the system prompt and on the latest
message. `cache_read_tokens` per step makes cache misses visible.

## Proactive agents (Phase 5, ADR 0010)

A 5-minute worker tick works out which scheduled jobs are due in `TIMEZONE` (with a grace window
for missed runs) and queues them; each brief is one row per local date. Facts are gathered in
code and handed to a read-only writer (the orchestrator with its own prompt and only read tools)
as citable search results. The commitment check is a template, no model. The bot delivers new
briefs to Telegram; the web Briefs page shows them.

## Safety model

- Risk levels on every tool: `read` and `write_internal` run freely (the latter logged);
  `external` tools never execute inside the loop. They write an `approvals` row and return
  "queued for approval". After approval (web or Telegram) an executor runs the action and writes
  `actions_audit`.
- Consequence: text inside a saved web page or email cannot make BrainOS act outside itself. At
  worst it creates a pending approval that the user sees with full details.
- Retrieved content is passed as tool results / search results, never as system instructions.
- Single user now; `user_id` on every table for later.

## Environments

- Local: docker compose Postgres (port 5433), API on :8000, web on :3000.
- CI: GitHub Actions with a pgvector service container; no paid API calls.
- Production (Phase 6): Supabase Postgres (used as plain Postgres, not Supabase Auth/Storage, to
  stay portable) + a host for API/worker/web, to be decided.
