# Common commands. Run `make help` for the list.
.DEFAULT_GOAL := help
WEB := apps/web
API := apps/api

help: ## Show this help
	@grep -hE '^[a-zA-Z_-]+:.*?## ' $(MAKEFILE_LIST) | awk 'BEGIN{FS=":.*?## "}{printf "  %-12s %s\n", $$1, $$2}'

setup: ## Install Python and web dependencies
	uv sync
	cd $(WEB) && pnpm install

up: ## Start Postgres (docker compose)
	docker compose up -d --wait

down: ## Stop Postgres (data is kept)
	docker compose down

migrate: ## Apply database migrations
	cd $(API) && uv run alembic upgrade head

migration: ## Autogenerate a migration: make migration m="add foo"
	cd $(API) && uv run alembic revision --autogenerate -m "$(m)"

api: ## Run the API with reload on :8000
	uv run uvicorn brainos.api.app:app --factory --reload --port 8000

web: ## Run the web app on :3000
	cd $(WEB) && pnpm dev

lint: ## Lint and type-check everything
	uv run ruff check .
	uv run ruff format --check .
	uv run mypy
	cd $(WEB) && pnpm lint && pnpm format:check && pnpm typecheck

fmt: ## Auto-format everything
	uv run ruff check --fix .
	uv run ruff format .
	cd $(WEB) && pnpm format

test: ## Run all tests (needs `make up`)
	uv run pytest
	cd $(WEB) && pnpm test

check: lint test ## Everything CI runs

.PHONY: help setup up down migrate migration api web lint fmt test check
