.DEFAULT_GOAL := help
.PHONY: help install lint format typecheck test check up down ps logs clean compose-check

PROFILE ?= core
COMPOSE := docker compose --env-file .env -f infra/compose/compose.yaml --profile $(PROFILE)

help: ## List targets
	@grep -E '^[a-z.-]+:.*## ' $(MAKEFILE_LIST) | awk -F ':.*## ' '{printf "  %-14s %s\n", $$1, $$2}'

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

.env: .env.example
	@test -f .env || { cp .env.example .env && echo "Created .env from .env.example"; }

up: .env ## Start a compose profile (PROFILE=core by default) and wait until healthy
	$(COMPOSE) up -d --wait --wait-timeout 180
ifeq ($(PROFILE),core)
	$(COMPOSE) run --rm --no-deps lakekeeper-init
endif

down: .env ## Stop the profile, keep data volumes
	$(COMPOSE) down

ps: .env ## Show service status
	$(COMPOSE) ps -a

logs: .env ## Follow logs (SERVICE=name for one service)
	$(COMPOSE) logs -f $(SERVICE)

clean: .env ## Stop the profile and DELETE its data volumes
	$(COMPOSE) down -v

compose-check: .env ## Validate compose.yaml
	$(COMPOSE) config --quiet
