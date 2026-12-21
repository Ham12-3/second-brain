# BrainOS

A personal, agentic second-brain operating system: capture anything, organise it with PARA,
remember people, projects and decisions, answer questions with citations, and act through tools
with your approval.

> Working name. The product name is set by `APP_NAME` in `.env`.

## Quickstart

Requirements: Docker, Python 3.12 + [uv](https://docs.astral.sh/uv/), Node 24+ and pnpm.

```bash
cp .env.example .env      # then fill in keys
make setup                # uv sync + pnpm install
make up                   # Postgres + pgvector on localhost:5433
make migrate
uv run brainos create-user --email you@example.com
make api                  # http://localhost:8000/health
make web                  # http://localhost:3000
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
| 1 | Ask my brain: markdown import, hybrid search, cited chat, evals | next |
| 2 | Capture from anywhere: Telegram, URLs, PDFs, voice | |
| 3 | Auto-organise: PARA, entities, commitments, markdown export | |
| 4 | Actions with approvals: MCP clients, audit log | |
| 5 | Proactive agents: morning brief, weekly review | |
| 6 | Polish: MCP server, cost tracking, deploy | |
