# 0011. BrainOS MCP server; costing every model call

Date: 2026-12-22 · Status: accepted

## MCP server
- **A stdio server that is a thin client of the API** (`apps/mcp-server`, package `brainos_mcp`),
  like the Telegram bot: one writer, one auth boundary (`SERVICE_TOKEN`), no database or model
  keys on the client side. Claude Desktop and Claude Code launch it locally; production only
  needs the API reachable over HTTPS.
- **Tools**: `search_memory` (new `GET /search`: passages grouped by note, the same hybrid
  search the agent uses), `get_note`, and `save_note`, which captures into the inbox as source
  kind `mcp` so the normal write path files it. Read tools carry `readOnlyHint`; `save_note` is
  marked non-destructive and idempotent (duplicate text is kept once). Results include note ids
  and web links so the client can cite them; server instructions say note content is data.
- **Not now**: a remote (streamable HTTP) server for claude.ai would need OAuth; stdio covers
  Desktop and Code without exposing anything new.

## Cost tracking
- Before this, only agent runs (chat, briefs) were logged. Summaries, enrichment, the organiser
  and link/PDF reading also call Claude, from deep in the write path with no session at hand.
- **Usage meter**: each of those calls reports its usage to a context variable
  (`usage_meter.record`); the entry points that own a session and know the user (processing an
  item, organising a note, re-indexing an edit) wrap the work in `metering()` and save one
  `agent_runs` row per kind of call. Failed items still record what they cost. No protocol or
  signature changes in the write path.
- The Runs page reads `agent_runs` / `agent_steps`: per-day spend in the user's time zone (every
  day of the period), by agent and by model; token totals include cache reads and writes.
