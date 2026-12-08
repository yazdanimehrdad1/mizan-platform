# Developer commands. Run `make help` to list them.
# Everything goes through `uv run`, so there is no virtualenv to activate.

.DEFAULT_GOAL := help
.PHONY: help install dev bot db-up db-down format lint typecheck test check eval migrate deploy

help: ## List available commands
	@grep -E '^[a-z]+:.*## ' $(MAKEFILE_LIST) | awk 'BEGIN {FS = ":.*## "}; {printf "  %-10s %s\n", $$1, $$2}'

install: ## Install Python 3.12 and all dependencies from uv.lock
	uv sync --locked

dev: ## Run the web app locally with auto-reload on http://127.0.0.1:8000
	uv run uvicorn app.main:create_app --factory --reload

bot: ## Run the Telegram bot locally (polling); Ctrl+C to stop
	uv run python -m app.telegram.polling

db-up: ## Start the local Postgres servers (Docker): dev on 54329, tests on 54330
	docker compose up -d --wait

db-down: ## Stop the local Postgres (data is kept in a Docker volume)
	docker compose down

format: ## Auto-format code
	uv run ruff format .

lint: ## Lint (and auto-fix what is safe)
	uv run ruff check --fix .

typecheck: ## Strict type check
	uv run pyright

test: db-up ## Run all tests (needs Docker for the local Postgres; no paid API calls)
	uv run pytest

check: db-up ## All four gates, exactly as CI runs them (no auto-fixing)
	uv run ruff format --check .
	uv run ruff check .
	uv run pyright
	uv run pytest

eval: ## Golden-message evals against real LLMs (costs money: about $0.05 a run)
	uv run pytest tests/evals -m eval -o addopts=""

migrate: ## Apply SQL migrations to DATABASE_URL and set the app role's password
	uv run python -m app.db.migrate

deploy: ## Deploy to Railway (needs the Railway CLI, logged in and linked: see docs/DEPLOY.md)
	railway up --detach
