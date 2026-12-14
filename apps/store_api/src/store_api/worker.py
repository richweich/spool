"""store-worker: background work for the store, starting with stored webhook events.

Same codebase and image as store-api, a separate process (`store-worker`). It takes one pending
event at a time, `FOR UPDATE SKIP LOCKED`: two workers never take the same event, and neither
waits for the other. Each event is applied in its own transaction, so one bad event can't hold
back the rest.

Retries: an event whose payment isn't in the database yet, or that fails unexpectedly, waits
with exponential backoff and tries again. After MAX_ATTEMPTS it is marked `failed` for a
person to look at; so is an event that contradicts the order (money for a declined order).
"""

import asyncio
import contextlib
import signal
from datetime import datetime, timedelta

import structlog
from prometheus_client import Counter, start_http_server
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from store_api.clock import Clock, WallClock
from store_api.db import create_engine, create_sessionmaker
from store_api.log import configure_logging
from store_api.models import WebhookEvent
from store_api.payment_events import PaymentNotFound, apply_event
from store_api.settings import Settings

log = structlog.get_logger(__name__)

MAX_ATTEMPTS = 10
EVENTS = Counter(
    "store_worker_webhook_events_total", "Webhook events handled by the worker.", ["outcome"]
)


def backoff(attempts: int) -> timedelta:
    """2 s, 4 s, 8 s... capped at 10 minutes. ~30 minutes in total before giving up."""
    return timedelta(seconds=min(2**attempts, 600))


async def process_next(sessionmaker: async_sessionmaker[AsyncSession], clock: Clock) -> bool:
    """Apply the next due event, if any. Returns whether there was one."""
    now = clock.now()
    async with sessionmaker() as db:
        event = await db.scalar(
            select(WebhookEvent)
            .where(WebhookEvent.status == "pending", WebhookEvent.process_after <= now)
            .order_by(WebhookEvent.process_after)
            .limit(1)
            .with_for_update(skip_locked=True)
        )
        if event is None:
            return False
        event.attempts += 1
        outcome: str  # Applied, or the worker's own "retry" and "gave_up"
        try:
            async with (
                db.begin_nested()
            ):  # a failure undoes the event's changes, not the bookkeeping
                outcome = await apply_event(db, event, now)
        except PaymentNotFound as exc:
            outcome = _retry_later(event, now, f"payment {exc} not found yet")
        except Exception as exc:
            log.exception("webhook_event_failed", event_id=event.provider_event_id)
            outcome = _retry_later(event, now, f"{type(exc).__name__}: {exc}")
        else:
            if outcome == "conflict":
                event.status = "failed"
                event.last_error = "contradicts the order's state; needs a person (refund?)"
            else:
                event.status = "processed"
                event.last_error = None
            event.processed_at = now
        await db.commit()
    EVENTS.labels(outcome=outcome).inc()
    log.info(
        "webhook_event_handled",
        event_id=event.provider_event_id,
        type=event.type,
        outcome=outcome,
        attempts=event.attempts,
    )
    return True


def _retry_later(event: WebhookEvent, now: datetime, error: str) -> str:
    event.last_error = error
    if event.attempts >= MAX_ATTEMPTS:
        event.status = "failed"
        return "gave_up"
    event.process_after = now + backoff(event.attempts)
    return "retry"


async def run(settings: Settings, clock: Clock, stop: asyncio.Event) -> None:
    engine = create_engine(settings)
    sessionmaker = create_sessionmaker(engine)
    log.info("worker_started")
    try:
        while not stop.is_set():
            try:
                busy = await process_next(sessionmaker, clock)
            except Exception:
                # Database down, for example: keep the process up and try again shortly.
                log.exception("worker_iteration_failed")
                busy = False
            if not busy:
                with contextlib.suppress(TimeoutError):  # nothing to do: nap, or stop early
                    await asyncio.wait_for(stop.wait(), timeout=settings.worker_poll_seconds)
    finally:
        await engine.dispose()
        log.info("worker_stopped")


def main() -> None:
    settings = Settings()  # type: ignore[call-arg]  # required fields come from the environment
    configure_logging(settings.log_level)
    start_http_server(settings.worker_metrics_port)  # /metrics; the health check reads it too

    async def _main() -> None:
        stop = asyncio.Event()
        loop = asyncio.get_running_loop()
        for sig in (signal.SIGTERM, signal.SIGINT):
            loop.add_signal_handler(sig, stop.set)  # finish the current event, then exit
        await run(settings, WallClock(), stop)

    asyncio.run(_main())
