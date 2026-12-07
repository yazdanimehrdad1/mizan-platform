# Developer commands. Run `make help` to list them.
# Everything goes through `uv run`, so there is no virtualenv to activate.

.DEFAULT_GOAL := help
.PHONY: help install dev format lint typecheck test check eval migrate deploy

help: ## List available commands
	@grep -E '^[a-z]+:.*## ' $(MAKEFILE_LIST) | awk 'BEGIN {FS = ":.*## "}; {printf "  %-10s %s\n", $$1, $$2}'

install: ## Install Python 3.12 and all dependencies from uv.lock
	uv sync --locked

dev: ## Run the app locally with auto-reload on http://127.0.0.1:8000
	uv run uvicorn app.main:create_app --factory --reload

format: ## Auto-format code
	uv run ruff format .

lint: ## Lint (and auto-fix what is safe)
	uv run ruff check --fix .

typecheck: ## Strict type check
	uv run pyright

test: ## Run unit + contract tests (no paid API calls)
	uv run pytest

check: ## All four gates, exactly as CI runs them (no auto-fixing)
	uv run ruff format --check .
	uv run ruff check .
	uv run pyright
	uv run pytest

eval: ## Golden-message evals against real LLMs (costs money; Phase 2+)
	@echo "No evals yet: golden evals arrive in Phase 2."

migrate: ## Apply SQL migrations to Supabase (Phase 1+)
	@echo "No migrations yet: the database arrives in Phase 1."

deploy: ## Deploy to Railway (Phase 6)
	@echo "No deploy yet: Railway deploy arrives in Phase 6."
