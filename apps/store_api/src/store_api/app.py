import logging
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

import uvicorn
from fastapi import Depends, FastAPI
from redis.asyncio import Redis

from store_api import (
    __version__,
    addresses_api,
    api,
    auth,
    cart_api,
    catalog_api,
    checkout_api,
    csrf,
    devices,
    errors,
    gift_cards_api,
    health,
    observability,
    orders_api,
    webhooks_api,
)
from store_api.clock import Clock, WallClock
from store_api.db import create_engine, create_sessionmaker
from store_api.log import configure_logging
from store_api.migrate import head_revision
from store_api.payments import FakeProvider, PaymentProvider
from store_api.ratelimit import RateLimiter
from store_api.settings import Settings
from store_api.stripe_provider import StripeProvider


def create_payment_provider(settings: Settings) -> PaymentProvider:
    match settings.payment_provider:
        case "fake":
            return FakeProvider()
        case "stripe":
            if settings.stripe_secret_key is None:  # Settings refuses this; for the type checker
                raise ValueError("payment_provider=stripe needs stripe_secret_key")
            return StripeProvider.from_secret_key(settings.stripe_secret_key.get_secret_value())


def create_app(
    settings: Settings | None = None,
    clock: Clock | None = None,
    payment_provider: PaymentProvider | None = None,
) -> FastAPI:
    settings = settings or Settings()  # type: ignore[call-arg]  # required fields come from env
    configure_logging(settings.log_level)
    # /readyz reads the schema revision through Alembic, which logs at INFO on every probe.
    # The API never migrates (store-api-migrate does), so only Alembic warnings matter here.
    logging.getLogger("alembic").setLevel(logging.WARNING)

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        app.state.settings = settings
        app.state.clock = clock or WallClock()
        app.state.payment_provider = payment_provider or create_payment_provider(settings)
        app.state.head_revision = head_revision(settings)
        app.state.engine = create_engine(settings)
        app.state.sessionmaker = create_sessionmaker(app.state.engine)
        # Short timeouts: when Redis is down, rate limiting fails open fast instead of making
        # every login wait for a connection that won't come.
        redis = Redis.from_url(settings.redis_url, socket_timeout=0.25, socket_connect_timeout=0.25)
        app.state.ratelimiter = RateLimiter(redis)
        yield
        await redis.aclose()
        await app.state.engine.dispose()

    app = FastAPI(
        title="Spool store API",
        version=__version__,
        lifespan=lifespan,
        # CSRF check on every route (ADR-0004): secure by default, no endpoint can forget it.
        dependencies=[Depends(csrf.csrf_protect)],
    )
    devices.install(app, settings)
    observability.install(app)  # installed last, so it runs first and times everything
    errors.install(app)
    app.include_router(health.router)
    app.include_router(api.router)
    app.include_router(auth.router)
    app.include_router(catalog_api.router)
    app.include_router(cart_api.router)
    app.include_router(checkout_api.router)
    app.include_router(gift_cards_api.router)
    app.include_router(orders_api.router)
    app.include_router(orders_api.config_router)
    app.include_router(webhooks_api.router)
    app.include_router(addresses_api.router)
    return app


def main() -> None:
    settings = Settings()  # type: ignore[call-arg]
    # log_config=None keeps uvicorn from replacing our JSON logging setup.
    uvicorn.run(create_app(settings), host=settings.host, port=settings.port, log_config=None)
