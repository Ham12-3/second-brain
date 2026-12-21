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
uv run brainos hash-password   # put the output in WEB_PASSWORD_HASH; set SESSION_SECRET too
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

## Docs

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
| 4 | Actions with approvals: MCP clients, audit log | next |
| 5 | Proactive agents: morning brief, weekly review | |
| 6 | Polish: MCP server, cost tracking, deploy | |
