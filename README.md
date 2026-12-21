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
make web                  # http://localhost:3000 -> sign in -> Chat
make eval                 # retrieval scores; `make eval answers=1` for answer quality
make check                # lint + tests
```

## Docs

- [Architecture](docs/architecture.md)
- [Decision records](docs/decisions/)
- [CLAUDE.md](CLAUDE.md): commands and conventions

## Status

| Phase | Scope | State |
|---|---|---|
| 0 | Foundations: repo, schema, tooling, CI | done |
| 1 | Ask my brain: markdown import, hybrid search, cited chat, evals | done |
| 2 | Capture from anywhere: Telegram, URLs, PDFs, voice | next |
| 3 | Auto-organise: PARA, entities, commitments, markdown export | |
| 4 | Actions with approvals: MCP clients, audit log | |
| 5 | Proactive agents: morning brief, weekly review | |
| 6 | Polish: MCP server, cost tracking, deploy | |
