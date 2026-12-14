"""`POST /webhooks/stripe`: Stripe telling us what happened to a payment.

Outside /api on purpose: Stripe calls store-api directly; the web app's proxy never forwards
it, and the browser never sees it (not in the OpenAPI schema either).

Three rules, each for a way webhooks go wrong:
1. **Anyone can POST here**, so the body must carry Stripe's signature (HMAC-SHA256 of the
   timestamp and the raw body with our `whsec_` secret). The timestamp must be recent, so a
   captured request can't be replayed later. No session or CSRF token applies: this caller is
   a server, and the signature is its credential.
2. **Stripe delivers at least once**, so the event is stored by its ID, and a repeat is a
   no-op that still answers 200 (otherwise Stripe keeps retrying it).
3. **Stripe retries when we're slow**, so nothing is processed here: the event is stored and
   the worker applies it (worker.py).
"""

import json
from typing import Any

import stripe
import structlog
from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse
from sqlalchemy.dialects.postgresql import insert

from store_api.models import WebhookEvent
from store_api.settings import Settings

router = APIRouter(prefix="/webhooks", include_in_schema=False)
log = structlog.get_logger(__name__)
# How old a signed request may be (Stripe's own default for construct_event).
REPLAY_WINDOW_SECONDS = 300


def _refuse(reason: str) -> JSONResponse:
    return JSONResponse({"error": {"code": "invalid_webhook", "message": reason}}, status_code=400)


@router.post("/stripe")
async def stripe_webhook(request: Request) -> JSONResponse:
    settings: Settings = request.app.state.settings
    secret = settings.stripe_webhook_secret
    if secret is None or not secret.get_secret_value():
        # Not configured (fake provider): refuse rather than accept unverifiable events.
        return JSONResponse(
            {"error": {"code": "not_found", "message": "Not found."}}, status_code=404
        )
    body = await request.body()  # the exact bytes Stripe signed; never re-serialized JSON
    try:
        stripe.WebhookSignature.verify_header(
            body,
            request.headers.get("stripe-signature"),
            secret.get_secret_value(),
            # Explicit: verify_header skips the timestamp check when tolerance is None (its
            # default), which would let a captured request be replayed forever.
            tolerance=REPLAY_WINDOW_SECONDS,
        )
    except stripe.SignatureVerificationError:
        log.warning("stripe_webhook_signature_invalid")
        return _refuse("Signature check failed.")
    try:
        event: dict[str, Any] = json.loads(body)
        event_id, event_type = str(event["id"]), str(event["type"])
    except (ValueError, KeyError, TypeError):
        return _refuse("Not a Stripe event.")

    now = request.app.state.clock.now()
    async with request.app.state.sessionmaker() as db:
        stored = await db.scalar(
            insert(WebhookEvent)
            .values(
                provider="stripe",
                provider_event_id=event_id,
                type=event_type,
                payload=event,
                received_at=now,
                process_after=now,
            )
            .on_conflict_do_nothing(constraint="webhook_events_provider_event_id_key")
            .returning(WebhookEvent.id)
        )
        await db.commit()
    log.info(
        "stripe_webhook_received", event_id=event_id, type=event_type, duplicate=stored is None
    )
    return JSONResponse({"received": True})
