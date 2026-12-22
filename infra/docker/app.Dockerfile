# One image for the API, the worker and the Telegram bot (they differ only in command).
# Build from the repo root: docker build -f infra/docker/app.Dockerfile .

# GitHub's MCP server as a binary, so the worker needs no Docker socket (which would give the
# container root on the host). Pinned: bump with config/mcp_servers*.yaml and re-run mcp-tools.
FROM ghcr.io/github/github-mcp-server:v2.4.1 AS github-mcp

FROM python:3.12-slim-bookworm

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    UV_COMPILE_BYTECODE=1 \
    UV_LINK_MODE=copy \
    UV_PYTHON_DOWNLOADS=never \
    UV_PROJECT_ENVIRONMENT=/app/.venv

# tzdata: zoneinfo needs it for Europe/London schedules.
RUN apt-get update \
    && apt-get install -y --no-install-recommends tzdata ca-certificates \
    && rm -rf /var/lib/apt/lists/*

COPY --from=ghcr.io/astral-sh/uv:0.13.17 /uv /usr/local/bin/uv
COPY --from=github-mcp /server/github-mcp-server /usr/local/bin/github-mcp-server

WORKDIR /app

# Dependencies first (cached until the lock file changes).
COPY pyproject.toml uv.lock .python-version ./
COPY apps/api/pyproject.toml apps/api/
COPY apps/bot/pyproject.toml apps/bot/
COPY apps/mcp-server/pyproject.toml apps/mcp-server/
RUN uv sync --frozen --no-dev --no-install-workspace

COPY config config
COPY apps/api apps/api
COPY apps/bot apps/bot
COPY apps/mcp-server apps/mcp-server
RUN uv sync --frozen --no-dev

RUN useradd --system --uid 10001 --home-dir /app brainos \
    && mkdir -p /data/blobs \
    && chown brainos /data/blobs
USER brainos

ENV PATH=/app/.venv/bin:$PATH \
    ENVIRONMENT=production \
    BLOB_DIR=/data/blobs \
    MCP_CONFIG_PATH=/app/config/mcp_servers.production.yaml

EXPOSE 8000
HEALTHCHECK --interval=30s --timeout=5s --start-period=20s \
    CMD ["python", "-c", "import urllib.request as u; u.urlopen('http://127.0.0.1:8000/health', timeout=4)"]

# The worker and bot override this; their healthcheck is disabled in compose.
CMD ["uvicorn", "brainos.api.app:app", "--factory", "--host", "0.0.0.0", "--port", "8000", \
     "--proxy-headers", "--forwarded-allow-ips", "*"]
