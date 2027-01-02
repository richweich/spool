"""store-worker: background work for the store: stored webhook events, customer emails,
shipments, and orders nobody came back to pay.

Same codebase and image as store-api, a separate process (`store-worker`). It takes one pending
event at a time, `FOR UPDATE SKIP LOCKED`: two workers never take the same event, and neither
waits for the other. Each event is applied in its own transaction, so one bad event can't hold
back the rest.

Retries: an event whose payment isn't in the database yet, or that fails unexpectedly, waits
with exponential backoff and tries again. After MAX_ATTEMPTS it is marked `failed` for a
person to look at; so is an event that contradicts the order (money for a declined order).

Emails (ADR-0013) use the same queue mechanics: one due email at a time, skip-locked, built
from the order and handed to SMTP, then marked `sent`. A send that fails (Mailpit down) waits
with the same backoff. Delivery is at least once: a crash after SMTP accepted the message but
before the commit sends it again on restart. Gift card emails wait for their day in the same
queue; each send makes the card a new code (ADR-0021), so after a resend the newest one works.

Shipments move on the same way, one due move per transaction (fulfillment.py), and so do unpaid
orders past their deadline (abandoned.py) and reviews nobody decided in time (reviews.py).
"""

import asyncio
import contextlib
import signal
from datetime import datetime, timedelta

import structlog
from prometheus_client import Counter, Gauge, start_http_server
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from payguard.common.logging import configure_logging
from store_api.abandoned import end_next_abandoned_order
from store_api.clock import Clock, WallClock
from store_api.db import create_engine, create_sessionmaker
from store_api.emails import (
    Mailer,
    SmtpMailer,
    gift_card_email,
    order_confirmation,
    order_not_confirmed,
)
from store_api.fulfillment import move_next_shipment
from store_api.gift_card_ledger import balance_cents, lock_card
from store_api.gift_cards import issue, new_code
from store_api.models import Email, WebhookEvent
from store_api.payment_events import TooEarly, apply_event
from store_api.payments import PaymentProvider
from store_api.providers import create_payment_provider
from store_api.reviews import count_due_soon, reject_next_overdue
from store_api.settings import Settings

log = structlog.get_logger(__name__)

MAX_ATTEMPTS = 10
EVENTS = Counter(
    "store_worker_webhook_events_total", "Webhook events handled by the worker.", ["outcome"]
)
EMAILS = Counter("store_worker_emails_total", "Emails handled by the worker.", ["kind", "outcome"])
SHIPMENTS = Counter(
    "store_worker_shipment_moves_total", "Shipment moves by the worker.", ["kind", "status"]
)
ABANDONED = Counter(
    "store_worker_abandoned_orders_total", "Unpaid orders past their deadline.", ["outcome"]
)
OVERDUE_REVIEWS = Counter(
    "store_worker_overdue_reviews_total",
    "Reviews nobody decided in time, rejected by the store.",
    ["outcome"],
)
# The alert (monitoring phase): above 0 means a held order is a day from being rejected unseen.
REVIEWS_DUE_SOON = Gauge(
    "store_worker_reviews_due_soon", "Open reviews within a day of their deadline, or past it."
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
        except TooEarly as exc:
            outcome = _retry_later(event, now, str(exc))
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


async def send_next_email(
    sessionmaker: async_sessionmaker[AsyncSession], clock: Clock, mailer: Mailer, sender: str
) -> bool:
    """Send the next due email, if any. Returns whether there was one.

    The row stays locked while SMTP is called (seconds at most, with the timeout), so a second
    worker skips it instead of sending it too.
    """
    now = clock.now()
    async with sessionmaker() as db:
        email = await db.scalar(
            select(Email)
            .where(Email.status == "pending", Email.send_after <= now)
            .order_by(Email.send_after)
            .limit(1)
            .with_for_update(skip_locked=True)
        )
        if email is None:
            return False
        email.attempts += 1
        try:
            sent = await _send(db, email, mailer, sender, now)
        except Exception as exc:
            # No address in the log: it's personal data, and the email ID finds it if needed.
            log.warning("email_send_failed", email_id=str(email.id), error=type(exc).__name__)
            email.last_error = f"{type(exc).__name__}: {exc}"
            if email.attempts >= MAX_ATTEMPTS:
                email.status = "failed"
                outcome = "gave_up"
            else:
                email.send_after = now + backoff(email.attempts)
                outcome = "retry"
        else:
            email.status = outcome = "sent" if sent else "canceled"
            email.sent_at = now if sent else None
            email.last_error = None
        await db.commit()
    EMAILS.labels(kind=email.kind, outcome=outcome).inc()
    log.info(
        "email_handled",
        email_id=str(email.id),
        order_id=str(email.order_id),
        kind=email.kind,
        outcome=outcome,
        attempts=email.attempts,
    )
    return True


async def _send(db: AsyncSession, email: Email, mailer: Mailer, sender: str, now: datetime) -> bool:
    """Whether it was sent: False if there is nothing to send anymore."""
    if email.gift_card_id is None:
        build = order_not_confirmed if email.kind == "order_not_confirmed" else order_confirmation
        await mailer.send(await build(db, email.order_id, sender=sender, now=now))
        return True
    # Locked while it is sent: voiding the card waits, instead of being overwritten by `issue`.
    card = await lock_card(db, email.gift_card_id)
    if card is None:  # its emails are deleted with it
        raise RuntimeError(f"gift card {email.gift_card_id} is gone")
    if card.status == "canceled" or card.voided_at:  # voided while the email was waiting
        return False
    if card.status == "pending":  # its email is queued when the order is paid
        raise RuntimeError(f"gift card {card.id} is {card.status}")
    left = await balance_cents(db, card.id) if card.status == "issued" else None  # a resend
    code = new_code()
    await mailer.send(gift_card_email(card, code, sender=sender, now=now, left_cents=left))
    # Only after the mail server took it: a failed send leaves no code behind (ADR-0021).
    await issue(db, card, code, now)
    return True


async def advance_shipment(sessionmaker: async_sessionmaker[AsyncSession], clock: Clock) -> bool:
    """Make the next due shipment move, if any. Returns whether there was one."""
    shipment = await move_next_shipment(sessionmaker, clock)
    if shipment is None:
        return False
    SHIPMENTS.labels(kind=shipment.kind, status=shipment.status).inc()
    log.info(
        "shipment_moved",
        shipment_id=str(shipment.id),
        order_id=str(shipment.order_id),
        kind=shipment.kind,
        status=shipment.status,
        next_move_at=shipment.next_move_at.isoformat() if shipment.next_move_at else None,
    )
    return True


async def end_abandoned_order(
    sessionmaker: async_sessionmaker[AsyncSession], clock: Clock, provider: PaymentProvider
) -> bool:
    """End the next unpaid order past its deadline, if any. Returns whether there was one."""
    ended = await end_next_abandoned_order(sessionmaker, clock, provider)
    if ended is None:
        return False
    ABANDONED.labels(outcome=ended.outcome).inc()
    log.info("abandoned_order_handled", order_id=str(ended.order_id), outcome=ended.outcome)
    return True


async def reject_overdue_review(
    sessionmaker: async_sessionmaker[AsyncSession], clock: Clock, provider: PaymentProvider
) -> bool:
    """Reject the next review past its deadline, if any. Returns whether there was one."""
    REVIEWS_DUE_SOON.set(await count_due_soon(sessionmaker, clock))
    rejected = await reject_next_overdue(sessionmaker, clock, provider)
    if rejected is None:
        return False
    OVERDUE_REVIEWS.labels(outcome=rejected.outcome).inc()
    log.warning(
        "overdue_review_rejected", order_id=str(rejected.order_id), outcome=rejected.outcome
    )
    return True


async def run(
    settings: Settings, clock: Clock, stop: asyncio.Event, mailer: Mailer | None = None
) -> None:
    engine = create_engine(settings)
    sessionmaker = create_sessionmaker(engine, settings)
    mailer = mailer or SmtpMailer(
        settings.smtp_host, settings.smtp_port, settings.smtp_timeout_seconds
    )
    provider = create_payment_provider(settings)
    log.info("worker_started")
    try:
        while not stop.is_set():
            try:
                # Payments first: an email can wait a second, a paid order shouldn't.
                handled_event = await process_next(sessionmaker, clock)
                sent_email = await send_next_email(sessionmaker, clock, mailer, settings.mail_from)
                moved_shipment = await advance_shipment(sessionmaker, clock)
                # Last: a payment event waiting above settles its order better than a cancel.
                ended_order = await end_abandoned_order(sessionmaker, clock, provider)
                rejected = await reject_overdue_review(sessionmaker, clock, provider)
                busy = handled_event or sent_email or moved_shipment or ended_order or rejected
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
