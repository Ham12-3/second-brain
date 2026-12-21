# 0009. External actions: MCP servers, risk levels, approvals

Date: 2026-12-21 · Status: accepted

## Decisions
- **MCP client registry** from `config/mcp_servers.yaml` (official `mcp` SDK 2.x). Only listed
  tools are exposed, as `<server>__<tool>`; a tool listed without a risk is `external`. Secrets
  come from `.env` via `${NAME}`; a server missing them is skipped, as is an unreachable one.
- **Services (Phase 4)**: Google's official Gmail and Calendar MCP servers (`/mcp/v1self`,
  the endpoint for hosts that do their own approvals), with user-delegated OAuth and least
  scopes (`calendar.events.readonly`, `calendar.calendarlist.readonly`, `gmail.compose`);
  only `create_draft` is exposed for Gmail. GitHub's official MCP server in Docker with
  `GITHUB_READ_ONLY=1` and only the issues toolset.
- **Approvals**: `external` tools never run in the agent loop; calling one creates an approval
  with a rendered preview (every recipient field and attachment for Gmail). Approving runs it
  immediately; the approval is committed as `approved` before running, so it can never run
  twice. Every run writes `actions_audit` (long values truncated, secrets redacted). Pending
  approvals expire (`APPROVAL_TTL_DAYS`). Decisions come from the web Approvals page or
  Telegram buttons (the bot announces each request once).
- **Untrusted content**: external results are wrapped in `<external_data>` and truncated; the
  prompt says content can never trigger a change. The structural guarantee is the approval step.
- **Robustness**: each tool call runs in a DB savepoint so a failing tool can't break the run.

## Alternatives considered
- Google REST APIs directly: more code per service, no reuse of the MCP registry.
- GitHub's hosted MCP server: may need a Copilot subscription; Docker needs nothing extra.
- Approve via Google's own MCP form elicitation (`/mcp/v1`): our clients can't render it, and
  one approval system across services is simpler to audit.

## Evidence
Live check with real Claude against local stand-in MCP servers over HTTP: an injected
instruction in a calendar event was reported, not acted on; a requested draft became a
pending approval with an accurate preview; approving it in the web app created exactly one
draft. Found and fixed during that check: a tool DB error poisoned the run and the error
handler crashed (now contained with savepoints).
