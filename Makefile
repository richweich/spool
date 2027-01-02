.DEFAULT_GOAL := help
.PHONY: help install lint format typecheck test check py-check web-install web-check admin api-client up down ps logs clean compose-check e2e-up e2e

PROFILE ?= core
COMPOSE_ALL := docker compose --env-file .env -f infra/compose/compose.yaml
COMPOSE := $(COMPOSE_ALL) --profile $(PROFILE)

help: ## List targets
	@grep -E '^[a-z.-]+:.*## ' $(MAKEFILE_LIST) | awk -F ':.*## ' '{printf "  %-14s %s\n", $$1, $$2}'

install: web-install ## Install locked deps (Python and web) and git hooks
	uv sync --locked --all-packages
	uv run pre-commit install

web-install: ## Install apps/web deps from pnpm-lock.yaml
	pnpm --dir apps/web install --frozen-lockfile

lint: ## Ruff lint and format check (no changes)
	uv run --locked --all-packages ruff check .
	uv run --locked --all-packages ruff format --check .

format: ## Apply ruff fixes and formatting
	uv run --locked --all-packages ruff check --fix .
	uv run --locked --all-packages ruff format .

typecheck: ## mypy strict
	uv run --locked --all-packages mypy

test: ## pytest
	uv run --locked --all-packages pytest

stripe-check: .env ## StripeProvider against the real Stripe sandbox (STORE_STRIPE_SECRET_KEY in .env)
	uv run --locked --all-packages --env-file .env pytest -m stripe_sandbox apps/store_api/tests

DISPUTES := charge.dispute.created,charge.dispute.updated,charge.dispute.funds_withdrawn
REFUNDS := refund.created
stripe-listen: ## Forward Stripe sandbox events to the local store-api (leave it running)
	stripe listen --events payment_intent.succeeded,payment_intent.amount_capturable_updated,payment_intent.payment_failed,$(DISPUTES),$(REFUNDS) \
		--forward-to localhost:$${STORE_API_PORT:-8000}/webhooks/stripe

# End-to-end tests (ADR-0014): the store with fake payments, so no Stripe keys and the same
# result every run, and signup, payment and gift card limits that fit a test run's many new
# customers from one IP.
# Shell variables beat .env, so this works whatever .env says. `make up PROFILE=store` goes back.
e2e-up: .env ## Start the store for end-to-end tests (fake payments, per-IP limits raised)
	STORE_PAYMENT_PROVIDER=fake STORE_SIGNUPS_PER_IP=1000 STORE_PAY_ATTEMPTS_PER_IP=1000 \
		STORE_GIFT_CARD_FAILURES_PER_IP=1000 STORE_GIFT_CARD_CHECKS_PER_IP=1000 \
		$(MAKE) up PROFILE=store

e2e: ## Playwright end-to-end tests against the running store (start it with `make e2e-up`)
	pnpm --dir apps/web exec playwright test

web-check: ## apps/web: generated API types current, ESLint, TypeScript, Vitest, production build
	pnpm --dir apps/web api:check
	pnpm --dir apps/web lint
	pnpm --dir apps/web typecheck
	pnpm --dir apps/web test
	pnpm --dir apps/web build

admin: ## Make an account an admin in the running store: make admin EMAIL=you@example.com
	$(COMPOSE_ALL) --profile store exec store-api store-api-make-admin "$(EMAIL)"

api-client: ## Regenerate store-api's OpenAPI schema and the web app's TypeScript types from it
	uv run --locked --all-packages store-api-openapi
	pnpm --dir apps/web api:types

py-check: lint typecheck test ## Python: lint, types, tests

check: py-check web-check ## Everything CI runs

.env: .env.example
	@test -f .env || { cp .env.example .env && echo "Created .env from .env.example"; }
	@# Append settings added to .env.example since .env was created; existing values stay as they are.
	@missing=$$(awk -F= 'NR == FNR { have[$$1]; next } /^[A-Z_]+=/ && !($$1 in have)' .env .env.example); \
	if [ -n "$$missing" ]; then \
		printf '\n%s\n' "$$missing" >> .env; \
		echo "Added to .env from .env.example:"; echo "$$missing" | cut -d= -f1 | sed 's/^/  /'; \
	fi
	@touch .env

up: .env ## Start a compose profile (PROFILE=core|store|stream) and wait until healthy
	$(COMPOSE) up -d --build --wait --wait-timeout 180
ifeq ($(PROFILE),core)
	$(COMPOSE) run --rm --no-deps lakekeeper-init
endif

# Every profile, not just PROFILE: after `make up PROFILE=store`, a plain `make down` must not
# leave the store running.
down: .env ## Stop every profile's services, keep data volumes
	$(COMPOSE_ALL) --profile '*' down

ps: .env ## Show service status
	$(COMPOSE) ps -a

logs: .env ## Follow logs (SERVICE=name for one service)
	$(COMPOSE) logs -f $(SERVICE)

clean: .env ## Stop the profile and DELETE its data volumes
	$(COMPOSE) down -v

compose-check: .env ## Validate compose.yaml (all profiles)
	$(COMPOSE_ALL) --profile '*' config --quiet
