"""Liveness and readiness probes.

/healthz: the process is up. Never touches dependencies, so a database outage doesn't make the
orchestrator restart healthy API containers in a loop.
/readyz: this instance can serve traffic: the database answers and its schema is at the
migration head this build expects. Load balancers stop routing here while it returns 503.
"""

import asyncio

import structlog
from alembic.runtime.migration import MigrationContext
from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse
from sqlalchemy import Connection
from sqlalchemy.ext.asyncio import AsyncEngine

# Kept out of the OpenAPI schema: probes are for the orchestrator, not API clients.
router = APIRouter(tags=["health"], include_in_schema=False)
log = structlog.get_logger(__name__)


@router.get("/healthz")
async def healthz() -> dict[str, str]:
    return {"status": "ok"}


@router.get("/readyz")
async def readyz(request: Request) -> JSONResponse:
    engine: AsyncEngine = request.app.state.engine
    expected: str | None = request.app.state.head_revision
    try:
        async with asyncio.timeout(request.app.state.settings.readiness_timeout_seconds):
            async with engine.connect() as conn:
                current = await conn.run_sync(_current_revision)
    except Exception as exc:  # any failure here means "not ready"; the reason goes to the log
        log.warning("readiness_check_failed", check="database", error=type(exc).__name__)
        return _unavailable("database")
    if current != expected:
        log.warning(
            "readiness_check_failed", check="migrations", current=current, expected=expected
        )
        return _unavailable("migrations")
    return JSONResponse({"status": "ok"})


def _current_revision(conn: Connection) -> str | None:
    # None when the database has never been migrated (no alembic_version table).
    return MigrationContext.configure(conn).get_current_revision()


def _unavailable(reason: str) -> JSONResponse:
    return JSONResponse({"status": "unavailable", "reason": reason}, status_code=503)
