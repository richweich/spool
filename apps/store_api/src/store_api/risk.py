"""The store's side of the risk decision (S6): build the request, ask PayGuard's `POST /decide`
with a deadline, fall back when there is no answer, and record what decided (ADR-0028).

- **Deadline.** Checkout waits at most `risk_timeout_seconds` (150 ms) for the whole call,
  connection included. A slow PayGuard must not make every customer wait.
- **Fallback policy (ADR-0028).** No answer, a 503, an error or an answer that doesn't parse:
  the store decides. Small card payments with no gift cards are allowed; everything else goes to
  review. Never block: an outage isn't evidence of fraud. Gift cards always wait, since they
  can't be taken back once sent.
- **Recorded either way**, in the payment's transaction: a `risk_decisions` row (the audit
  trail) and a `risk.decided` event. `fallback_used` and a metric make an outage visible.
"""

import asyncio
import time
import uuid
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Annotated, Literal, Protocol

import httpx2
import structlog
from fastapi import Depends, Request
from prometheus_client import Counter, Histogram
from pydantic import ValidationError
from sqlalchemy import exists, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from payguard.common import schemas as events
from payguard.common.risk import (
    Reason,
    RiskCard,
    RiskCart,
    RiskDecision,
    RiskDevice,
    RiskOrder,
    RiskRequest,
    RiskSession,
    RiskShipping,
    RiskUser,
)
from store_api import outbox
from store_api.models import (
    Address,
    Cart,
    Device,
    LoginEvent,
    Order,
    OrderItem,
    Product,
    Shipment,
    User,
)
from store_api.models import RiskDecision as RiskDecisionRow
from store_api.payments import CardPreview
from store_api.settings import Settings

log = structlog.get_logger(__name__)

FallbackReason = Literal["timeout", "unavailable", "error"]

DECISIONS = Counter(
    "store_risk_decisions_total",
    "Risk decisions, PayGuard's or the fallback's.",
    ["decision", "source"],
)
FALLBACKS = Counter("store_risk_fallbacks_total", "Times the fallback policy decided.", ["reason"])
LATENCY = Histogram(
    "store_risk_decide_seconds",
    "Time the store waited for a risk decision.",
    buckets=(0.005, 0.01, 0.025, 0.05, 0.1, 0.15, 0.2, 0.5),
)

# ADR-0028: what the fallback lets through without a person looking.
FALLBACK_MODEL_VERSION = "fallback/1"
FALLBACK_MAX_CARD_CENTS = 4_000

# Orders whose money moved: they count as a customer's history.
PAID_STATUSES = ("paid", "partially_refunded", "refunded", "disputed")

# Email providers anyone can sign up at, and throwaway inboxes. Short lists on purpose: the
# signal is the category, and the simulator (S7) draws from the same names.
FREE_EMAIL_DOMAINS = frozenset(
    {"gmail.com", "yahoo.com", "outlook.com", "hotmail.com", "icloud.com", "aol.com",
     "proton.me", "protonmail.com", "gmx.com", "mail.com"}
)  # fmt: skip
DISPOSABLE_EMAIL_DOMAINS = frozenset(
    {"mailinator.com", "guerrillamail.com", "10minutemail.com", "temp-mail.org", "yopmail.com",
     "trashmail.com", "sharklasers.com", "getnada.com", "dispostable.com", "maildrop.cc"}
)  # fmt: skip


class RiskUnavailable(Exception):
    def __init__(self, reason: FallbackReason, detail: str) -> None:
        super().__init__(f"{reason}: {detail}")
        self.reason: FallbackReason = reason


class RiskService(Protocol):
    async def decide(self, request: RiskRequest) -> RiskDecision:
        """PayGuard's decision, or RiskUnavailable."""
        ...

    async def aclose(self) -> None: ...


class HttpRiskService:
    def __init__(
        self,
        base_url: str,
        timeout_seconds: float,
        transport: httpx2.AsyncBaseTransport | None = None,  # tests: a mock or PayGuard in-process
    ) -> None:
        self._timeout = timeout_seconds
        self._client = httpx2.AsyncClient(
            base_url=base_url, timeout=timeout_seconds, transport=transport
        )

    async def decide(self, request: RiskRequest) -> RiskDecision:
        try:
            # The client's timeout is per step (connect, send, read); this bounds them together.
            async with asyncio.timeout(self._timeout):
                response = await self._client.post(
                    "/decide",
                    content=request.model_dump_json(),
                    headers={"Content-Type": "application/json"},
                )
        except (TimeoutError, httpx2.TimeoutException):
            raise RiskUnavailable("timeout", f"no answer within {self._timeout}s") from None
        except httpx2.ConnectError as error:  # down, or not resolvable: nobody to ask
            raise RiskUnavailable("unavailable", type(error).__name__) from None
        except httpx2.HTTPError as error:
            raise RiskUnavailable("error", type(error).__name__) from None
        if response.status_code == 503:
            raise RiskUnavailable("unavailable", "PayGuard couldn't decide")
        if response.status_code != 200:
            raise RiskUnavailable("error", f"HTTP {response.status_code}")
        try:
            return RiskDecision.model_validate_json(response.content)
        except ValidationError:
            raise RiskUnavailable("error", "the answer didn't match the contract") from None

    async def aclose(self) -> None:
        await self._client.aclose()


class NoRiskService:
    """No PayGuard configured (a store started on its own): every decision is the fallback's,
    and says so."""

    async def decide(self, request: RiskRequest) -> RiskDecision:
        raise RiskUnavailable("unavailable", "no PayGuard URL configured")

    async def aclose(self) -> None:
        return None


def create_risk_service(settings: Settings) -> RiskService:
    if settings.payguard_url is None:
        log.warning("risk_service_not_configured")
        return NoRiskService()
    return HttpRiskService(settings.payguard_url, settings.risk_timeout_seconds)


def get_risk_service(request: Request) -> RiskService:
    service: RiskService = request.app.state.risk_service
    return service


Risk = Annotated[RiskService, Depends(get_risk_service)]


def fallback(request: RiskRequest, latency_ms: float) -> RiskDecision:
    """ADR-0028: allow a small card payment that buys no gift cards, review the rest."""
    order = request.order
    if order.card_amount_cents <= FALLBACK_MAX_CARD_CENTS and order.gift_card_cents_bought == 0:
        rule, decision = "fallback_small_order", "allow"
        detail = f"PayGuard didn't answer; ${order.card_amount_cents / 100:,.2f} with no gift cards"
    else:
        rule, decision = "fallback_review", "review"
        detail = "PayGuard didn't answer; too big or buys gift cards, so a person checks it"
    return RiskDecision(
        decision=decision,  # type: ignore[arg-type]  # the two literals above
        score=None,
        rules_fired=[rule],
        reasons=[Reason(rule=rule, detail=detail)],
        model_version=FALLBACK_MODEL_VERSION,
        latency_ms=latency_ms,
    )


@dataclass(frozen=True)
class Decided:
    decision: RiskDecision
    fallback_reason: FallbackReason | None

    @property
    def fallback_used(self) -> bool:
        return self.fallback_reason is not None


async def decide(
    db: AsyncSession,
    service: RiskService,
    http_request: Request,
    settings: Settings,
    order: Order,
    card: CardPreview | None,
    now: datetime,
) -> Decided:
    """Ask PayGuard about this payment attempt (or fall back) and record the answer. Doesn't
    commit: the row and its event belong to the payment's transaction."""
    request = await build_request(db, http_request, settings, order, card, now)
    started = time.perf_counter()
    fallback_reason: FallbackReason | None = None
    try:
        decision = await service.decide(request)
    except RiskUnavailable as error:
        fallback_reason = error.reason
        FALLBACKS.labels(error.reason).inc()
        log.warning("risk_fallback", order_id=str(order.id), reason=error.reason, error=str(error))
        decision = fallback(request, _ms(started))
    waited_ms = _ms(started)
    LATENCY.observe(waited_ms / 1000)
    DECISIONS.labels(decision.decision, "fallback" if fallback_reason else "payguard").inc()
    decided = Decided(decision, fallback_reason)
    _record(db, request, order, decided, round(waited_ms), now)
    log.info(
        "risk_decided",
        order_id=str(order.id),
        request_id=str(request.request_id),
        decision=decision.decision,
        rules_fired=decision.rules_fired,
        fallback_reason=fallback_reason,
        latency_ms=round(waited_ms, 1),
    )
    return decided


def _record(
    db: AsyncSession,
    request: RiskRequest,
    order: Order,
    decided: Decided,
    waited_ms: int,
    now: datetime,
) -> None:
    decision = decided.decision
    db.add(
        RiskDecisionRow(
            order_id=order.id,
            request_id=request.request_id,
            decision=decision.decision,
            score=decision.score,
            rules_fired=decision.rules_fired,
            reasons=[reason.model_dump() for reason in decision.reasons],
            model_version=decision.model_version,
            latency_ms=waited_ms,
            fallback_used=decided.fallback_used,
            fallback_reason=decided.fallback_reason,
            decided_at=now,
        )
    )
    payload = events.RiskDecided(
        order_id=order.id,
        user_id_hash=request.user.id_hash,
        decision=decision.decision,
        score=decision.score,
        rules_fired=tuple(decision.rules_fired),
        model_version=decision.model_version,
        latency_ms=waited_ms,
        fallback_used=decided.fallback_used,
    )
    outbox.record(
        db,
        events.RiskDecidedEvent(event_id=outbox.new_event_id(), event_time=now, payload=payload),
    )


def _ms(started: float) -> float:
    return (time.perf_counter() - started) * 1000


async def build_request(
    db: AsyncSession,
    http_request: Request,
    settings: Settings,
    order: Order,
    card: CardPreview | None,
    now: datetime,
) -> RiskRequest:
    """Everything PayGuard gets about this attempt, from the store's own records. Identifiers
    leave only as keyed hashes; times are the Clock's (ADR-0006)."""
    hashes = outbox.hashes(db)
    user = await db.get_one(User, order.user_id)
    items = (
        await db.execute(
            select(
                OrderItem.quantity,
                OrderItem.unit_price_cents,
                OrderItem.personalization,
                Product.category,
            )  # fmt: skip
            .join(Product, Product.id == OrderItem.product_id)
            .where(OrderItem.order_id == order.id)
        )
    ).all()
    shipments = (await db.scalars(select(Shipment).where(Shipment.order_id == order.id))).all()
    addresses = sorted({s.address_hash for s in shipments if s.address_hash})
    address_hash = addresses[0] if addresses else None  # one checkout address per order
    dates = [s.delivery_date for s in shipments if s.delivery_date is not None]
    earlier = (Order.user_id == order.user_id) & (Order.id != order.id)

    prior_paid, prior_disputes = (
        await db.execute(
            select(
                func.count().filter(Order.status.in_(PAID_STATUSES)),
                func.count().filter(Order.status == "disputed"),
            ).where(earlier)
        )
    ).one()
    seen_before = address_hash is not None and bool(
        await db.scalar(
            select(
                exists().where(
                    earlier,
                    Order.status.in_(PAID_STATUSES),
                    Shipment.order_id == Order.id,
                    Shipment.address_hash == address_hash,
                )
            )
        )
    )
    saved_at = (
        await db.scalar(
            select(func.min(Address.created_at)).where(
                Address.user_id == order.user_id, Address.normalized_hash == address_hash
            )
        )
        if address_hash
        else None
    )
    address_added_last_day = bool(
        await db.scalar(
            select(
                exists().where(
                    Address.user_id == order.user_id, Address.created_at > now - timedelta(days=1)
                )
            )
        )
    )
    logins_last_hour = await db.scalar(
        select(func.count()).where(
            LoginEvent.user_id == order.user_id,
            LoginEvent.kind == "login",
            LoginEvent.success.is_(True),
            LoginEvent.event_time > now - timedelta(hours=1),
        )
    )
    cart_created = await db.scalar(select(Cart.created_at).where(Cart.id == order.cart_id))
    user_agent = await db.scalar(select(Device.user_agent).where(Device.id == order.device_id))
    actor = hashes.actor(http_request, settings)

    return RiskRequest(
        request_id=uuid.uuid4(),
        event_time=now,
        order=RiskOrder(
            id=order.id,
            total_cents=order.total_cents,
            card_amount_cents=order.card_amount_cents,
            currency=order.currency,
            item_count=sum(quantity for quantity, *_ in items),
            max_item_price_cents=max((price for _, price, *_ in items), default=0),
            categories=sorted({category for *_, category in items}),
            gift_card_cents_bought=sum(
                quantity * price
                for quantity, price, _, category in items
                if category == "gift-cards"
            ),
            gift_card_cents_redeemed=order.gift_card_cents,
            has_personalization=any(personalization for _, _, personalization, _ in items),
            promo_code_used=order.promo_code is not None,
        ),
        cart=RiskCart(age_seconds=_seconds(now, cart_created or order.created_at)),
        shipping=RiskShipping(
            is_gift=order.is_gift,
            shipment_count=len(shipments),
            ship_countries=sorted({s.country for s in shipments if s.country}),
            address_hash=address_hash,
            recipient_seen_before_by_user=seen_before,
            address_saved_days_ago=_days(now, saved_at) if saved_at else None,
            delivery_date_days_out=max(0, (min(dates) - now.date()).days) if dates else None,
        ),
        user=RiskUser(
            id_hash=hashes.of(order.user_id),
            account_age_days=_days(now, user.created_at),
            email_domain_type=email_domain_type(user.email),
            prior_paid_orders=prior_paid,
            prior_disputes=prior_disputes,
        ),
        device=RiskDevice(
            id_hash=actor.device_id_hash,
            ip_hash=actor.ip_hash,
            ip_country=None,  # no IP lookup yet
            user_agent_family=user_agent_family(user_agent),
        ),
        card=(
            RiskCard(
                fingerprint_hash=hashes.maybe(card.fingerprint),
                brand=card.brand,
                country=card.country,
                funding=_funding(card.funding),
            )
            if card is not None
            else None
        ),
        session=RiskSession(
            seconds_on_checkout=_seconds(now, order.created_at),
            logins_last_hour=logins_last_hour or 0,
            address_added_last_day=address_added_last_day,
        ),
    )


def email_domain_type(email: str) -> Literal["free", "disposable", "other"]:
    domain = email.rsplit("@", 1)[-1].lower()
    if domain in DISPOSABLE_EMAIL_DOMAINS:
        return "disposable"
    return "free" if domain in FREE_EMAIL_DOMAINS else "other"


def user_agent_family(user_agent: str | None) -> str | None:
    """The browser, coarsely. Order matters: Edge's and Chrome's strings both say Safari."""
    if not user_agent:
        return None
    for marker, family in (("Edg/", "Edge"), ("Firefox/", "Firefox"), ("Chrome/", "Chrome"),
                           ("Safari/", "Safari")):  # fmt: skip
        if marker in user_agent:
            return family
    return "Other"


def _funding(funding: str | None) -> Literal["credit", "debit", "prepaid", "unknown"]:
    if funding == "credit":
        return "credit"
    if funding == "debit":
        return "debit"
    return "prepaid" if funding == "prepaid" else "unknown"


def _seconds(now: datetime, then: datetime) -> float:
    return max(0.0, (now - then).total_seconds())


def _days(now: datetime, then: datetime) -> float:
    return _seconds(now, then) / 86_400
