#!/usr/bin/env bash
# Copy this checkout to the server and (re)start BrainOS there (docs/deploy.md).
#   infra/deploy/deploy.sh user@host        (REMOTE_DIR defaults to ~/brainos)
# The server's infra/deploy/.env is never copied or overwritten: create it there once.
set -euo pipefail

host=${1:?usage: infra/deploy/deploy.sh user@host}
dir=${REMOTE_DIR:-brainos}
cd "$(dirname "$0")/../.."

# Excluded paths are also protected from --delete, so the server's .env survives.
rsync -az --delete \
  --include '.env.example' --exclude '.env' --exclude '.env.*' \
  --exclude '.git' --exclude '.venv' --exclude 'node_modules' --exclude '.next' \
  --exclude 'data' --exclude '__pycache__' --exclude '.mypy_cache' \
  --exclude '.pytest_cache' --exclude '.ruff_cache' --exclude 'tsconfig.tsbuildinfo' \
  --exclude 'apps/api/brainos/evals/results' \
  ./ "$host:$dir/"

# shellcheck disable=SC2029  # $dir is meant to expand here
ssh "$host" "set -e; cd '$dir/infra/deploy'
  if [ ! -f .env ]; then echo 'Create $dir/infra/deploy/.env first (copy .env.example).'; exit 1; fi
  docker compose build
  docker compose run --rm api brainos migrate
  docker compose up -d --remove-orphans
  docker compose ps"
