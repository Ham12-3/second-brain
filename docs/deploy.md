# Production deploy plan

Status: proposal for review (Phase 6). Nothing is deployed yet. Prices were checked on
22 Dec 2026 and change often (Hetzner raised prices twice in 2026), so confirm them on each
provider's page before buying. Prices are ex-VAT.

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

## Steps for A

1. **Supabase**: create a Pro project in London. In the SQL editor nothing is needed: our
   migrations create the `vector` extension. Copy the **session pooler** connection string and
   set `DATABASE_URL=postgresql+psycopg://…:5432/postgres`. Run `brainos migrate` once from your
   laptop against it.
2. **Images**: one Python image (API, worker and bot share it; include the `tzdata` package and
   Docker's CLI for the GitHub server) and one Next.js standalone image. Build in CI on `main`;
   run `brainos migrate` as a one-off before restarting.
3. **VPS**: Ubuntu LTS, SSH keys only, `ufw` allowing 22/80/443, unattended-upgrades, Docker.
   Compose services: `api`, `worker`, `bot`, `web`, `caddy`. Only Caddy is exposed:
   `brain.example.com` → web, `api.brain.example.com` → API. Mount `BLOB_DIR` as a volume.
4. **Secrets**: `.env` on the server (mode 600), never in the image. New values for production:
   `SESSION_SECRET`, `SERVICE_TOKEN`, `WEB_PASSWORD_HASH`. Set an Anthropic spend limit in the
   Console.
5. **Telegram**: keep long polling (no public webhook needed). Set `BRAINOS_WEB_URL` so source
   links open the deployed web app.
6. **MCP server** on your laptop: point `BRAINOS_API_URL` at `https://api.brain.example.com`.
7. **Backups**: Supabase's daily backups (7 days on Pro); nightly copy of `BLOB_DIR` and a
   `brainos export` (markdown, readable without BrainOS) to off-site storage. Restore once to
   prove it works.
8. **Watching it**: an uptime check on `/health`; the Runs page for spend; logs via
   `docker compose logs`. Scheduled briefs arriving each morning are themselves a health check.

## Before going live (code)

- Rate-limit `/login` and add security headers in Caddy.
- Serve the API only to the web app, bot and MCP server: it already requires a session or the
  service token on every route except `/health` and `/login`.
- `BRAINOS_API_URL` for the web app should be the internal Compose address (`http://api:8000`),
  not the public one.

## Sources

- [Supabase pricing](https://supabase.com/pricing) and
  [compute usage](https://supabase.com/docs/guides/platform/manage-your-usage/compute)
- [Fly.io resource pricing](https://fly.io/docs/about/pricing/) and
  [2026 pricing update](https://fly.io/pricing-update/)
- [Railway plans](https://docs.railway.com/pricing/plans)
- [Hetzner cost-optimised cloud](https://www.hetzner.com/cloud/cost-optimized),
  [Better Stack's 2026 Hetzner review](https://betterstack.com/community/guides/web-servers/hetzner-cloud-review/)
  (CX23 price rise)
