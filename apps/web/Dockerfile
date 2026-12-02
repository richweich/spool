# syntax=docker/dockerfile:1
# Build context is apps/web:  docker build apps/web
# Node matches the local toolchain (26 LTS); pnpm matches package.json "packageManager".

FROM node:26.13.1-trixie-slim AS build
# pnpm 12 downloads a native binary during install. Running it in the same layer means a
# truncated download fails the build instead of being cached as a binary that segfaults later.
RUN npm install --global pnpm@12.23.0 && pnpm --version
ENV NEXT_TELEMETRY_DISABLED=1
WORKDIR /app

# Dependencies first, in their own layer: code changes don't reinstall them.
COPY package.json pnpm-lock.yaml pnpm-workspace.yaml ./
RUN --mount=type=cache,target=/pnpm-store pnpm install --frozen-lockfile --store-dir /pnpm-store

COPY . .
RUN pnpm build

FROM node:26.13.1-trixie-slim
ENV NODE_ENV=production \
    NEXT_TELEMETRY_DISABLED=1 \
    HOSTNAME=0.0.0.0 \
    PORT=3000
WORKDIR /app
# `output: "standalone"` traces only the files the server needs (no full node_modules).
# Static assets aren't part of it, so copy them next to server.js.
COPY --from=build /app/.next/standalone ./
COPY --from=build /app/.next/static ./.next/static
COPY --from=build /app/public ./public
# Code stays root-owned and read-only; only Next's runtime cache is writable.
RUN mkdir -p .next/cache && chown node:node .next/cache
USER node
# 3000: the app. 9464: Prometheus metrics (src/observability/server.ts), internal only.
EXPOSE 3000 9464
CMD ["node", "server.js"]
