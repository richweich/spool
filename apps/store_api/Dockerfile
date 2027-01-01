# syntax=docker/dockerfile:1
# Build from the repo root (the uv workspace and its lockfile live there):
#   docker build -f apps/store_api/Dockerfile .
# Python matches ADR-0001 (3.12); uv matches [tool.uv] required-version.

FROM ghcr.io/astral-sh/uv:0.13.9 AS uv

FROM python:3.12.16-slim-trixie AS build
COPY --from=uv /uv /bin/uv
ENV UV_COMPILE_BYTECODE=1 \
    UV_LINK_MODE=copy \
    UV_PYTHON_DOWNLOADS=0 \
    UV_PROJECT_ENVIRONMENT=/app/.venv
WORKDIR /src

# Dependencies first, in their own layer: code changes don't reinstall them.
# --frozen, not --locked: the other workspace members aren't in the build context, so uv can't
# re-check the lockfile here. CI and pre-commit already fail when uv.lock is stale.
RUN --mount=type=cache,target=/root/.cache/uv \
    --mount=type=bind,source=uv.lock,target=uv.lock \
    --mount=type=bind,source=pyproject.toml,target=pyproject.toml \
    --mount=type=bind,source=apps/store_api/pyproject.toml,target=apps/store_api/pyproject.toml \
    uv sync --frozen --no-dev --package store-api --no-install-workspace

COPY pyproject.toml uv.lock ./
# The root package too: the store imports its event schemas from payguard.common (ADR-0025).
COPY src/payguard ./src/payguard
COPY apps/store_api ./apps/store_api
RUN --mount=type=cache,target=/root/.cache/uv \
    uv sync --frozen --no-dev --package store-api --no-editable

FROM python:3.12.16-slim-trixie
RUN groupadd --system --gid 10001 app \
    && useradd --system --uid 10001 --gid app --no-create-home --shell /usr/sbin/nologin app
# Owned by root and read-only for the app user: the process can't modify its own code.
COPY --from=build /app/.venv /app/.venv
ENV PATH=/app/.venv/bin:$PATH \
    PYTHONUNBUFFERED=1 \
    STORE_API_HOST=0.0.0.0
USER app
EXPOSE 8000
CMD ["store-api"]
