.DEFAULT_GOAL := help
.PHONY: help install lint format typecheck test check

help: ## List targets
	@grep -E '^[a-z-]+:.*## ' $(MAKEFILE_LIST) | awk -F ':.*## ' '{printf "  %-10s %s\n", $$1, $$2}'

install: ## Install locked deps and git hooks
	uv sync --locked
	uv run pre-commit install

lint: ## Ruff lint and format check (no changes)
	uv run --locked ruff check .
	uv run --locked ruff format --check .

format: ## Apply ruff fixes and formatting
	uv run --locked ruff check --fix .
	uv run --locked ruff format .

typecheck: ## mypy strict
	uv run --locked mypy

test: ## pytest
	uv run --locked pytest

check: lint typecheck test ## Everything CI runs
