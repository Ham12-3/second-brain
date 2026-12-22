# CLAUDE.md

Guidance for Claude Code (and humans) working in this repo. Keep it current.

## What this is

BrainOS (working name, set by `APP_NAME` in `.env` and nowhere else) is a personal, agentic
second-brain: capture → organise (PARA) → remember → answer with citations → act with approval.
Memory and retrieval quality come first, so they are tested and evaluated.

Built phase by phase. **Stop at the end of each phase for review**; don't start the next one
until the user says so. Current phase: **6 (Polish), done.** Deploy option A (Supabase + one
VPS) is built in `infra/` and tested locally; the user creates the Supabase project and server
(docs/deploy.md runbook).

## Commands

```bash
make setup     # uv sync + pnpm install
make up        # Postgres+pgvector on localhost:5433 (docker compose)
make migrate   # brainos migrate: our migrations + the job queue's
make api       # FastAPI on :8000
make web       # Next.js on :3000
make test      # pytest (real Postgres) + vitest
make lint      # ruff, ruff format --check, mypy --strict, eslint, prettier, tsc
make check     # lint + test (what CI runs)
make worker    # background worker (Procrastinate): captures, imports, scheduled briefs
make bot       # Telegram bot (needs TELEGRAM_BOT_TOKEN, SERVICE_TOKEN; API running)
make mcp       # BrainOS MCP server on stdio (Claude Desktop/Code normally launch it)
make deploy host=user@server   # rsync + build + migrate + restart on the server (infra/deploy)
make import dir=~/notes              # queue a markdown folder (or: brainos import DIR --inline)
make eval                            # retrieval evals, no model calls
make eval answers=1                  # + agent answers and LLM judge (costs money)
uv run brainos eval --organise       # + organise the vault and score the organiser (cents)
uv run brainos eval --briefs         # + organise, then write and judge both briefs (~15p)
uv run brainos eval --answers --briefs   # everything, incl. the 6 graph questions (~$1)
uv run brainos organise [--all]      # backfill PARA + knowledge graph for existing notes
uv run brainos export ~/BrainOS-export   # markdown, one file per note, PARA folders
uv run brainos connect-google        # one-time Google sign-in (Gmail drafts, Calendar read)
uv run brainos mcp-tools             # what external tools the agent can use, with risk
uv run brainos brief morning|weekly|commitments   # write a brief now (real model call)
make migration m="describe change"   # autogenerate, then REVIEW the file
uv run brainos create-user --email you@example.com
uv run brainos hash-password         # for WEB_PASSWORD_HASH
uv run brainos process-inbox         # re-queue inbox/failed items
```

Run `make eval` after any change to memory, search, chunking, enrichment or prompts (it
re-imports the fixture vault with Claude enrichment: a few cents). `--no-enrich` gives the
plain-keyword baseline. Enrichment varies run to run (about ±0.03 MRR): compare two runs. Results land in
`apps/api/brainos/evals/results/` (gitignored); compare `recall_at_5`, `mrr`, and with
`answers=1` `pass_rate`, `grounded`, `citation_precision`.

Docker CLI on this Mac lives at `/Applications/Docker.app/Contents/Resources/bin` (not on PATH by default).
Stdio MCP servers resolve their command via `mcp_registry.resolve_command`, which also checks there.

## Layout

```
apps/api/brainos/     Python package (FastAPI, agent, memory, jobs)
  config.py           all settings (pydantic-settings); model names come from env only
  logs.py             logging with secret redaction
  db/                 models/, enums.py, base.py (mixins, str_enum), migrations/ (Alembic)
  db/migrate.py       Alembic helpers; two branches: ours + Procrastinate's (always `heads`)
  ingest/             markdown parser, heading-aware chunker, summariser, vault import
  memory/             write.py (write path), search.py (hybrid search), embeddings.py,
                      organiser.py (Claude call) + graph.py (apply: entities, facts, tasks…)
  export.py           markdown export
  tools/mcp_registry.py  external MCP tools (allowlist, risk, untrusted wrapping)
  actions.py          approve/reject + run-once executor + audit (ADR 0009)
  proactive/          schedule (cron tick + grace), briefs (gather + read-only writer),
                      commitments (tell each escalation once), runner (ADR 0010)
  integrations/       Google OAuth, tool source wiring
config/mcp_servers.yaml  which external servers/tools exist and their risk levels
  agent/              orchestrator loop, model adapter, pricing, prompts/*.vN.md
  tools/              Tool + ToolRegistry (risk levels), memory tools
  jobs/               Procrastinate app + tasks
  api/                auth, chat (SSE), capture + inbox, library (notes, entities, tasks)
  ingest/extractors.py  links via Claude web fetch, PDFs via Claude (ADR 0007)
  storage.py          content-addressed blob store for uploads (BLOB_DIR)
  evals/              fixture vault, questions.yaml, metrics, runner
apps/api/tests/       pytest; real Postgres; each test rolls back
apps/web/             Next.js 16 (App Router, Cache Components on), Tailwind 4, shadcn/ui, Vitest
apps/bot/             Telegram bot: thin HTTP client of the API (brainos_bot package)
apps/mcp-server/      BrainOS MCP server (brainos_mcp): stdio, thin client of the API
  agent/usage_meter.py  costs model calls made outside the agent loop (ADR 0011)
  api/runs.py         runs, steps and costs by day/agent/model
docs/architecture.md  how it fits together; docs/decisions/ = ADRs
infra/docker/         production images (app: API/worker/bot; web); infra/deploy/ = compose,
                      Caddyfile, .env.example, deploy.sh; docs/deploy.md = runbook
```

## Conventions

- **Python**: 3.12, `uv`, ruff (line length 100), mypy strict on `brainos/`. Async SQLAlchemy 2 with
  psycopg 3 (`postgresql+psycopg://` only, enforced in config). Pydantic v2.
- **Never hard-code a model name.** Read `settings.agent_model` / `settings.fast_model`.
- **Every table has `user_id`** (except `users`). Nothing is hard-deleted: use `deleted_at`,
  `is_current`/`superseded_by_id`, or status columns.
- **Enums** are `StrEnum` in `db/enums.py`, stored as VARCHAR + CHECK via `str_enum()` (ADR 0005).
- **Migrations**: autogenerate, then read and fix the file. `test_migrations_match_models` fails if
  models and migrations drift. Extensions (`vector`) are created in migrations.
- **Anthropic only** (ADR 0006): no OpenAI or other AI providers. There are no embeddings by
  default (`EMBEDDING_PROVIDER=none`); keyword search is made semantic by Claude chunk
  enrichment (`ingest/enrich.py`, `prompts/enrich.vN.md`), indexed at tsvector weight C and
  never shown to the agent. The `vector(1536)` column and `Embedder` interface remain for a
  possible local model.
- **Secrets** only in `.env`. Never log secrets, tokens or full email bodies; `logs.RedactingFilter`
  is a backstop, not permission.
- **Captured content is data, not instructions.** Tools that act outside BrainOS (`external` risk)
  only ever create an approval; a separate executor runs them after the user approves.
- **Web**: this Next.js version differs from older ones. Read `apps/web/node_modules/next/dist/docs/`
  before writing Next code (see `apps/web/AGENTS.md`). Uncached data must render inside `<Suspense>`.
  The product name comes from the API, not from web config.
- **Prompts** live in `agent/prompts/<name>.vN.md`; add a new version rather than editing a
  released one, and re-run evals. Runs log `prompt_version` (`name.vN+hash`).
- **Agent loop**: history is append-only (thinking blocks must replay unchanged); the date
  goes in the user turn so tools+system stay cacheable; tool definitions are sorted.
- **Memory tools** return `search_result` blocks with source `note:<uuid>`; a tool_result
  holding search results may hold only search results. Graph tools group facts/promises by
  their source note for the same reason.
- **External actions** (ADR 0009): a tool that changes anything outside BrainOS must be
  `risk: external` in `config/mcp_servers.yaml`; it then only ever creates an approval.
  Never add send/delete/post tools without that. Tool calls run in a DB savepoint.
- **Background agents are read-only** (ADR 0010): brief writers get only `read` tools
  (`factory.read_only_registry` + `BRIEF_TOOL_SERVERS`). Gather facts in code, pass them as
  `search_result` blocks; don't give a scheduled agent a tool that changes anything.
- **Every model call is costed** (ADR 0011): a new Claude call outside the agent loop must call
  `usage_meter.record(...)`, and its entry point must run it inside `usage_meter.metering()`
  and `save()` the calls, or the Runs page undercounts.
- **New enum value = hand-written migration** for its CHECK constraint (use `op.f()` for the
  name); `test_enum_check_constraints_match_the_enums` fails until it exists.
- **Graph rules live in code** (`memory/graph.py`, ADR 0008): facts are never deleted (newer
  supersedes), tasks/commitments never deleted, hand-set PARA (`para_locked`) never changed.
  Change the organiser prompt by adding `organise.vN.md` and run `brainos eval --organise`.
- **Tests**: the model is faked with `tests/fakes.py::FakeChatModel`; embeddings with
  `FakeEmbedder`. No test makes a network call.
- **Tests alongside code.** Small focused commits (`feat(scope): …`, `fix:`, `build:`, `ci:`, `docs:`).
- **Ask before adding a paid service or a dependency not already in use.**

## Gotchas

- Postgres runs on **5433** locally (5432 was taken on the dev machine). CI uses 5432.
- `.env` empty values count as unset (`env_ignore_empty=True`).
- `zoneinfo` needs system tz data; slim Docker images will need the `tzdata` package.
- Alembic runs its own event loop: call `reset_database`/`upgrade` via `asyncio.to_thread`
  from async code.
- The ingest worker runs with concurrency 1 so wikilinks between notes processed together
  resolve.
- Web: route types (`PageProps`, `LayoutProps`) come from `next typegen`, which `pnpm typecheck`
  runs first; a fresh checkout has none until then.
- Port 8000 may be taken by another local project; run the API elsewhere and set
  `BRAINOS_API_URL` for the web app and bot.
- Bot tests live in `apps/bot/tests` without `__init__.py` (both test dirs can't be packages
  named `tests`).
- The queue retries only transient errors (`jobs/tasks.py::TRANSIENT_ERRORS`).
- Production reads `config/mcp_servers.production.yaml` (GitHub as a binary, no Docker in
  Docker). Change tools/risks in both files; `test_production_mcp_config_matches_dev` checks.
- `WEB_PASSWORD_HASH` contains `$`: keep it single-quoted in any `.env` Docker Compose reads.
- The production Compose project is `brainos-prod`; the dev one (Postgres) is `brainos`. Keep
  them distinct or a `down` in one can touch the other's containers and network.
- The web app's product name is cached ("use cache"): for about a minute after a fresh deploy
  it shows the fallback "Second brain".
