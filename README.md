# BrainOS

A personal, agentic second-brain operating system: capture anything, organise it with PARA,
remember people, projects and decisions, answer questions with citations, and act through tools
with your approval.

> Working name. The product name is set by `APP_NAME` in `.env`.

## Quickstart

Requirements: Docker, Python 3.12 + [uv](https://docs.astral.sh/uv/), Node 24+ and pnpm.

```bash
cp .env.example .env      # then set ANTHROPIC_API_KEY (the only AI provider)
make setup                # uv sync + pnpm install
make up                   # Postgres + pgvector on localhost:5433
make migrate
uv run brainos create-user --email you@example.com
uv run brainos hash-password   # paste the WEB_PASSWORD_HASH='…' line into .env; set SESSION_SECRET too
uv run brainos import ~/notes --inline   # or queue it and run `make worker`
make api                  # http://localhost:8000/health
make worker               # processes captures (links, PDFs, notes)
make web                  # http://localhost:3000 -> sign in -> Chat / Inbox
make bot                  # Telegram bot (see "Telegram setup" below)
uv run brainos organise   # file existing notes into PARA and build the knowledge graph
uv run brainos export ~/BrainOS-export   # read/edit your notes as markdown
make eval                 # retrieval scores; `make eval answers=1` for answer quality
make check                # lint + tests
```

## Telegram setup

1. Create a bot with [@BotFather](https://t.me/BotFather) and put its token in
   `TELEGRAM_BOT_TOKEN`.
2. Set `SERVICE_TOKEN` to a long random string
   (`python3 -c "import secrets; print(secrets.token_urlsafe(32))"`).
3. Run `make api`, `make worker` and `make bot`, then send `/start` to your bot. It replies
   with your chat ID; put it in `TELEGRAM_ALLOWED_CHAT_ID` and restart the bot.
4. Send text, links, PDFs or `.md`/`.txt` files to save them; `/ask <question>` to ask.

## Briefs

With `make worker` running, BrainOS writes (times in `TIMEZONE`, set in `.env`):

- a **morning brief** on weekdays at 07:30: today's calendar (if Google is connected), promises
  and tasks due, notes saved since the last brief, anything waiting for you;
- a **weekly review** on Sundays at 18:00: what you captured, what got done, what is stuck,
  quiet projects and suggested archive moves;
- a **promise check** daily at 08:00, only when a promise has newly become due soon or overdue.

Each appears on the **Briefs** page and in Telegram (reply `/ask …` to follow up). Missed runs
catch up when the worker comes back within a grace window. Write one now with
`uv run brainos brief morning|weekly|commitments`. The writers can only read: nothing in your
notes can make them send or change anything.

## Using BrainOS from Claude Desktop and Claude Code (MCP)

`brainos-mcp` is a small MCP server (stdio) with three tools: `search_memory`, `get_note` and
`save_note` (saves to the inbox; the worker files it). It talks to the BrainOS API, so the API
must be running, and reads `BRAINOS_API_URL` and `SERVICE_TOKEN` from `.env`.

Claude Code:

```bash
claude mcp add brainos --scope user -- uv run --directory /path/to/second-brain brainos-mcp
```

Claude Desktop (`claude_desktop_config.json`):

```json
{
  "mcpServers": {
    "brainos": {
      "command": "uv",
      "args": ["run", "--directory", "/path/to/second-brain", "brainos-mcp"]
    }
  }
}
```

Give the full path to `uv` (`which uv`) if Claude Desktop can't find it.

## Runs and costs

The **Runs** page lists every model call BrainOS makes (chat answers, briefs, and the
background summarise, enrich, organise and reading calls) with tokens, time and cost, plus
spend per day, per agent and per model. Costs are estimates from list prices in
`agent/pricing.py`.

## Connecting Google (Gmail drafts, Calendar)

BrainOS uses Google's official Gmail and Calendar MCP servers with your own OAuth client.

1. In the [Google Cloud console](https://console.cloud.google.com/), create or pick a project.
2. Enable four APIs: **Gmail API**, **Google Calendar API**, **Gmail MCP API**
   (`gmailmcp.googleapis.com`) and **Calendar MCP API** (`calendarmcp.googleapis.com`).
3. Google Auth Platform → set up the consent screen (External, add yourself as a test user, or
   use personal mode), then **Clients → Create client → Desktop app**. Tick
   **"Use this client for an AI-powered agent"** (requests fail with `invalid token` without it).
4. Put the client ID and secret in `.env` as `GOOGLE_OAUTH_CLIENT_ID` /
   `GOOGLE_OAUTH_CLIENT_SECRET`, then run `uv run brainos connect-google` and approve in the
   browser. It saves `GOOGLE_REFRESH_TOKEN` to `.env`. Scopes: read calendars and events,
   compose drafts. BrainOS can't send email.
5. `uv run brainos mcp-tools` should list `calendar__…` and `gmail__create_draft`.

## Connecting GitHub (read issues)

1. Create a [fine-grained token](https://github.com/settings/personal-access-tokens) with
   read-only **Issues** (and **Metadata**) permission on the repositories you want.
2. Put it in `.env` as `GITHUB_TOKEN`. Docker must be running: BrainOS starts GitHub's official
   MCP server (`ghcr.io/github/github-mcp-server`, pinned version) read-only with only the issues
   toolset. BrainOS finds Docker even when it isn't on your PATH.
   Fine-grained tokens only see the repositories you picked when creating them; a repository
   created later needs adding to the token.
3. `uv run brainos mcp-tools` should list `github__list_issues` and friends.

Anything that would change something outside BrainOS (today: Gmail drafts) waits on the
**Approvals** page or in Telegram until you approve it.

## Docs

- [docs/deploy.md](docs/deploy.md): production deploy (options, costs, and the runbook: `make deploy host=user@server`)

- [Architecture](docs/architecture.md)
- [Decision records](docs/decisions/)
- [CLAUDE.md](CLAUDE.md): commands and conventions

## Status

| Phase | Scope | State |
|---|---|---|
| 0 | Foundations: repo, schema, tooling, CI | done |
| 1 | Ask my brain: markdown import, hybrid search, cited chat, evals | done |
| 2 | Capture from anywhere: Telegram, links, PDFs, inbox (voice deferred) | done |
| 3 | Auto-organise: PARA, entities, commitments, markdown export | done |
| 4 | Actions with approvals: MCP clients, audit log | done |
| 5 | Proactive agents: morning brief, weekly review, commitment tracker | done |
| 6 | Polish: MCP server, cost tracking, more evals, deploy plan | done |
