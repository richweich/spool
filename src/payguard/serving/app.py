"""PayGuard decision service: `POST /decide` (S6, ADR-0027). The store calls it during checkout,
before charging, and waits at most about 150 ms.

v0 decides with rules only (`rules.py`) over the request and the velocity history kept in Redis
(`history.py`). When Redis can't answer, or its copy of the blocklist isn't loaded
(`blocklist_sync.py`, ADR-0031), the service answers 503 rather than deciding without them: one
fallback policy, in the store, covers "PayGuard can't decide" whatever the cause.

Every decision is logged with the inputs the rules used (hashes and counts, no personal data):
that log is how a decision gets explained later, and the start of feature logging.
"""

import time
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from typing import Annotated, Literal

import structlog
import uvicorn
from fastapi import Depends, FastAPI, Path, Request, Response
from fastapi.responses import JSONResponse
from prometheus_client import CONTENT_TYPE_LATEST, Counter, Histogram, generate_latest
from redis.asyncio import Redis
from redis.exceptions import RedisError

from payguard.common.logging import configure_logging
from payguard.common.risk import RiskDecision, RiskRequest
from payguard.common.schemas import BlockKind
from payguard.serving import history, rules
from payguard.serving.settings import Settings

log = structlog.get_logger(__name__)

DECISIONS = Counter("payguard_decisions_total", "Decisions returned.", ["decision"])
RULES_FIRED = Counter("payguard_rules_fired_total", "Rules that fired.", ["rule"])
UNAVAILABLE = Counter(
    "payguard_decide_unavailable_total",
    "Requests answered 503: Redis didn't answer in time, or the blocklist copy isn't loaded.",
    ["reason"],
)
LATENCY = Histogram(
    "payguard_decide_seconds",
    "Time to decide, as the service measures it.",
    buckets=(0.002, 0.005, 0.01, 0.02, 0.05, 0.1, 0.15, 0.25, 0.5),
)


def _redis(request: Request) -> Redis:
    client: Redis = request.app.state.redis
    return client


def create_app(settings: Settings) -> FastAPI:
    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        app.state.redis = Redis.from_url(
            settings.redis_url,
            socket_timeout=settings.redis_timeout_seconds,
            socket_connect_timeout=settings.redis_timeout_seconds,
        )
        try:
            yield
        finally:
            await app.state.redis.aclose()

    app = FastAPI(title="PayGuard decision service", lifespan=lifespan)

    # 503 is a JSONResponse, so the response model is named here, not taken from the annotation.
    @app.post("/decide", response_model=RiskDecision)
    async def decide(
        body: RiskRequest, redis: Annotated[Redis, Depends(_redis)]
    ) -> RiskDecision | JSONResponse:
        started = time.perf_counter()
        try:
            seen = await history.record_and_read(redis, body)
        except (RedisError, OSError) as error:
            UNAVAILABLE.labels("redis").inc()
            log.warning("decide_unavailable", request_id=str(body.request_id), error=str(error))
            return JSONResponse(
                {"error": {"code": "unavailable", "message": "History store unavailable."}},
                status_code=503,
            )
        except history.BlocklistNotLoaded:
            UNAVAILABLE.labels("blocklist").inc()
            log.warning("decide_blocklist_not_loaded", request_id=str(body.request_id))
            return JSONResponse(
                {"error": {"code": "blocklist_not_loaded", "message": "Blocklist not loaded."}},
                status_code=503,
            )
        verdict = rules.evaluate(body, seen)
        elapsed = time.perf_counter() - started
        LATENCY.observe(elapsed)
        DECISIONS.labels(verdict.decision).inc()
        for rule in verdict.rules_fired:
            RULES_FIRED.labels(rule).inc()
        log.info(
            "decided",
            request_id=str(body.request_id),
            order_id=str(body.order.id),
            decision=verdict.decision,
            rules_fired=verdict.rules_fired,
            history=seen.__dict__ | {"blocklisted": sorted(seen.blocklisted)},
            card_amount_cents=body.order.card_amount_cents,
            gift_card_cents_bought=body.order.gift_card_cents_bought,
            account_age_days=body.user.account_age_days,
            latency_ms=round(elapsed * 1000, 2),
        )
        return RiskDecision(
            decision=verdict.decision,
            score=None,
            rules_fired=verdict.rules_fired,
            reasons=verdict.reasons,
            model_version=rules.MODEL_VERSION,
            latency_ms=round(elapsed * 1000, 2),
        )

    @app.get("/healthz")
    async def healthz() -> dict[str, str]:
        return {"status": "ok"}

    @app.get("/readyz")
    async def readyz(redis: Annotated[Redis, Depends(_redis)]) -> JSONResponse:
        """Ready when Redis answers and the blocklist copy is loaded: what /decide needs."""
        try:
            loaded = bool(await redis.exists(history.BLOCKLIST_READY_KEY))
        except (RedisError, OSError):
            return JSONResponse({"status": "unavailable", "redis": "down"}, status_code=503)
        if not loaded:
            return JSONResponse(
                {"status": "unavailable", "redis": "ok", "blocklist": "loading"}, status_code=503
            )
        return JSONResponse({"status": "ok", "redis": "ok", "blocklist": "loaded"})

    @app.get("/blocklist/{kind}/{value_hash}")
    async def blocked(
        kind: BlockKind,
        value_hash: Annotated[str, Path(pattern=r"^[0-9a-f]{64}$")],
        redis: Annotated[Redis, Depends(_redis)],
    ) -> dict[Literal["blocked"], bool]:
        """Whether PayGuard's copy blocks this hash now: how a test or an operator sees that a
        change in the store reached PayGuard. Hashes only, nothing to learn from it."""
        return {"blocked": bool(await redis.sismember(history.blocklist_key(kind), value_hash))}

    @app.get("/metrics")
    async def metrics() -> Response:
        return Response(generate_latest(), media_type=CONTENT_TYPE_LATEST)

    return app


def main() -> None:
    settings = Settings()
    configure_logging(settings.log_level)
    uvicorn.run(create_app(settings), host=settings.host, port=settings.port, log_config=None)
