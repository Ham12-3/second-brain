# Production deploy plan

Status: **option A chosen; the images, Compose file and deploy script are built and tested
locally** (`infra/`). Nothing is deployed yet: the Supabase project and the server are yours
to create (steps below). Prices were checked on 22 Dec 2026 and change often (Hetzner raised
prices twice in 2026), so confirm them on each provider's page before buying. Prices are
ex-VAT.

## What has to run

| Process | Always on? | Needs |
|---|---|---|
| API (FastAPI) | yes | Postgres, Anthropic, the blob folder, HTTPS (web app, MCP server, bot) |
| Worker (Procrastinate) | **yes**: scheduled briefs, captures | Postgres with LISTEN/NOTIFY, the blob folder, Docker (GitHub MCP server) |
| Telegram bot | yes (long polling) | the API |
| Web app (Next.js) | yes | the API |
| MCP server | no: runs on your laptop over stdio | the API over HTTPS + `SERVICE_TOKEN` |
| Postgres 16 + pgvector | yes | backups |

Constraints that decide the hosting:

- **API and worker share `BLOB_DIR`** (uploaded PDFs and files). On a platform where they run on
  separate machines with separate disks (Fly.io, Render, Railway), that needs object storage
  first (an `S3BlobStore` behind the existing `storage.py` interface: a new dependency, so
  it's a decision for later).
- **The worker can't sleep**: no scale-to-zero, no free tiers that idle out.
- **Procrastinate uses LISTEN/NOTIFY**, so on Supabase use the direct connection or the
  **session** pooler (port 5432), never the transaction pooler (6543).
- **GitHub MCP runs in Docker.** Without Docker, point `config/mcp_servers.yaml` at GitHub's
  released `github-mcp-server` binary instead.
- **Your data is personal.** Keep it in the UK or EU: Supabase `eu-west-2` (London), app in
  London or Germany.

## Options

### A. Supabase for Postgres + one small VPS for everything else (recommended)

Supabase Pro project in London. A small VPS runs the API, worker, bot and web app with Docker
Compose behind Caddy (automatic HTTPS). Disk is shared, so blobs work as they do today, and
Docker is there for the GitHub server.

- **Cost**: Supabase Pro $25/month (includes $10 of compute: one Micro project, 8 GB disk,
  daily backups; never pauses) + a 2 vCPU / 4 GB VPS at about €5.50–6/month (Hetzner CX23
  after 2026's increases; a London droplet elsewhere costs more) ≈ **$32/month**.
- **For**: managed database with backups (the part you can't lose); cheapest setup that
  needs no code changes; one box to reason about; same Docker setup as local dev.
- **Against**: you patch the VPS (unattended-upgrades, SSH keys only, firewall); if it dies the
  app is down until you rebuild it (the data is safe in Supabase; blobs need their own backup).

### B. Everything on one VPS, Postgres included (cheapest)

The same Compose file plus the `pgvector/pgvector:pg16` container we use locally.

- **Cost**: ≈ €6/month for the VPS + ≈ €3–5/month for off-site backups ≈ **€10/month**.
- **For**: cheapest; nothing to sign up for; simplest networking.
- **Against**: backups and restores are yours (nightly `pg_dump` + the blob folder, copied
  off the box, and a restore you have actually tested). Drops Supabase from the brief.

### C. Supabase + Fly.io (most managed)

API, worker, bot and web as Fly machines in `lhr`. Needs the object-storage change for blobs
first, and the GitHub binary instead of Docker.

- **Cost**: Supabase $25 + four always-on machines. Fly's own pages put a 512 MB machine at
  roughly $3.20–4.40/month depending on the version of the page, so ≈ **$40–45/month**.
- **For**: deploys, TLS, secrets and restarts are handled; no server to patch.
- **Against**: dearer; one code change and one new dependency before it works; more moving
  parts to debug.

Railway (Hobby is $5/month including $5 of usage, then pay as you go) is a reasonable alternative to
Fly with the same blob constraint; four always-on services would likely land in the same range
as C.

## Recommendation: A

It keeps the brief's Supabase choice, needs no code changes, and puts the managed service where
it matters most (the database). Moving to C later is cheap if you'd rather not run a server;
moving to B saves about $25/month if you're happy owning backups.

## Runbook for A

What's in the repo:

| File | What it is |
|---|---|
| `infra/docker/app.Dockerfile` | One image for API, worker and bot: Python 3.12, `tzdata`, GitHub's MCP server binary (no Docker socket needed), runs as a non-root user |
| `infra/docker/web.Dockerfile` | Next.js standalone server, non-root |
| `infra/deploy/compose.yml` | `api`, `worker`, `web`, `caddy`, and `bot` (profile `telegram`). Only Caddy publishes ports |
| `infra/deploy/Caddyfile` | HTTPS for `<domain>` (web app) and `api.<domain>` (only the routes the MCP server uses: everything else is 404), security headers |
| `infra/deploy/.env.example` | Every production setting, with how to generate each secret |
| `infra/deploy/deploy.sh` | `make deploy host=user@server`: copies the code with rsync (never your `.env`), builds, migrates, restarts |
| `config/mcp_servers.production.yaml` | Same tools and risk levels as dev (a test enforces it); GitHub runs as a binary |

### 1. Supabase (you)

1. Create a project: region **London (eu-west-2)**, Pro plan, a strong database password.
2. **Connect → Session pooler** (port 5432). Copy the string and change the scheme to
   `postgresql+psycopg://`. URL-encode any special characters in the password. Never use the
   transaction pooler (6543): the job queue needs LISTEN/NOTIFY.
3. Nothing to do in the SQL editor: `brainos migrate` creates the `vector` extension and every
   table.

### 2. Server (you)

1. A Hetzner **CX23** (2 vCPU, 4 GB), Ubuntu 24.04, your SSH key, in Nuremberg or Falkenstein.
   Hetzner has no UK location; Germany adds about 15 ms to each database round trip to London,
   which is fine here. For UK-only hosting, a London droplet elsewhere costs more.
2. Basic hardening, as root:
   ```bash
   apt update && apt -y upgrade && apt -y install unattended-upgrades ufw
   ufw allow OpenSSH && ufw allow 80,443/tcp && ufw allow 443/udp && ufw enable
   ```
   Set `PasswordAuthentication no` in `/etc/ssh/sshd_config`. (Docker's published ports bypass
   `ufw`; only Caddy publishes any, and those are 80/443.)
3. Install Docker Engine and the Compose plugin from Docker's apt repository
   (docs.docker.com/engine/install/ubuntu). Optionally add a `deploy` user to the `docker` group
   and deploy as that user rather than root.

### 3. DNS (you)

A (and AAAA) records for `brain.example.com` **and** `api.brain.example.com` pointing at the
server. Caddy fetches certificates on first start, so DNS must resolve before step 5.

### 4. Production `.env` (you, on the server)

```bash
ssh root@your-server 'mkdir -p brainos/infra/deploy'
scp infra/deploy/.env.example root@your-server:brainos/infra/deploy/.env
ssh root@your-server 'chmod 600 brainos/infra/deploy/.env'
```

Then edit it on the server (`nano brainos/infra/deploy/.env`), so the secrets never sit in a
file on your laptop.

Fill in `BRAINOS_DOMAIN`, `DATABASE_URL`, `ANTHROPIC_API_KEY` and **new** `SESSION_SECRET`,
`SERVICE_TOKEN` and `WEB_PASSWORD_HASH` (make the hash on your laptop with
`uv run brainos hash-password` and paste the whole `WEB_PASSWORD_HASH='…'` line: the quotes
stop Docker reading the `$` signs as variables). The API refuses to start in production
without these, or with secrets shorter than 32 characters. Set a monthly spend limit for the
key in the Anthropic Console.

### 5. Deploy (from your laptop)

```bash
make deploy host=root@your-server
```

Copies the code, builds both images on the server (a few minutes the first time), runs the
migrations against Supabase, and starts everything. Then, once only:

```bash
ssh root@your-server 'cd brainos/infra/deploy && docker compose run --rm api brainos create-user --email you@example.com'
```

Open `https://brain.example.com` and sign in. Redeploy the same way after every change.

### 6. Your notes, Telegram, MCP, Google

- **Import notes** from your laptop straight into Supabase:
  `DATABASE_URL='<the Supabase URL>' uv run brainos import ~/notes --inline` (one Haiku call
  per note to organise it).
- **Telegram**: set `TELEGRAM_BOT_TOKEN` and `COMPOSE_PROFILES=telegram` in the server's `.env`,
  redeploy, send `/start`, put the chat ID it replies with in `TELEGRAM_ALLOWED_CHAT_ID`,
  redeploy. Long polling: no webhook to expose.
- **MCP server** on your laptop: `BRAINOS_API_URL=https://api.brain.example.com` and the same
  `SERVICE_TOKEN` in your laptop's `.env`.
- **Google**: run `uv run brainos connect-google` on your laptop and copy the three
  `GOOGLE_*` values into the server's `.env`.

### 7. Backups and watching it

- **Database**: Supabase daily backups (7 days on Pro).
- **Uploaded files** live in the `brainos-prod_blobs` volume. Until there's an automated copy,
  `docker run --rm -v brainos-prod_blobs:/b -v "$PWD":/out alpine tar czf /out/blobs.tgz -C /b .`
  makes one; copy it off the box. A nightly job for this (and `brainos export`) is still to do.
- **Health**: an uptime check on `https://api.brain.example.com/health`; spend on the Runs page;
  `docker compose logs -f api worker` for logs (rotated by Docker's `local` driver). Briefs
  arriving each morning are themselves a health check.

### Hardening already in place

- Failed logins are capped (10 per 15 minutes, then 429), and `/auth/*` isn't reachable on the
  public API host at all.
- The browser never calls the API: the web server reaches it at `http://api:8000` inside
  Docker's network.
- No secrets in images (`.dockerignore`); containers run as non-root users; the worker gets
  GitHub's binary instead of the Docker socket (which would be root on the host).
- The worker now logs through the same secret-redacting filter as the API.

## Sources

- [Supabase pricing](https://supabase.com/pricing) and
  [compute usage](https://supabase.com/docs/guides/platform/manage-your-usage/compute)
- [Fly.io resource pricing](https://fly.io/docs/about/pricing/) and
  [2026 pricing update](https://fly.io/pricing-update/)
- [Railway plans](https://docs.railway.com/pricing/plans)
- [Hetzner cost-optimised cloud](https://www.hetzner.com/cloud/cost-optimized),
  [Better Stack's 2026 Hetzner review](https://betterstack.com/community/guides/web-servers/hetzner-cloud-review/)
  (CX23 price rise)
