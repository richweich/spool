"""Decision service v0: rules only (S6, ADR-0027). Pure functions: a request and its history in,
a verdict out. No I/O, so every rule is tested on plain values.

Each rule looks at one risk and, when it fires, says what to do (`review` or `block`) and why in
words a reviewer can act on. The decision is the most severe of the rules that fired; no rule
firing means `allow`. Hard rules stay when a model arrives (Phase 2): a model scores, but a
blocklisted card is blocked whatever the score.

Thresholds are constants here, not settings: changing one changes who gets blocked, so it goes
through a PR with tests, like any other code.
"""

from collections.abc import Callable
from dataclasses import dataclass

from payguard.common.risk import Decision, Reason, RiskRequest

MODEL_VERSION = "rules/1"

CARD_TESTING_CARDS_PER_DEVICE_1H = 4
SHARED_CARD_USERS_24H = 3
CARD_ATTEMPTS_1H = 6
NEW_ACCOUNT_DAYS = 7
NEW_ACCOUNT_GIFT_CARD_CENTS_24H = 10_000
GIFT_CARD_CENTS_24H = 50_000
BRAND_NEW_ACCOUNT_DAYS = 1
BRAND_NEW_ACCOUNT_CARD_CENTS = 30_000


@dataclass(frozen=True)
class History:
    """What PayGuard has seen before, as of the request's event time. Counts include the request
    itself: it is recorded before the rules run."""

    card_attempts_1h: int = 0
    users_per_card_24h: int = 0
    cards_per_device_1h: int = 0
    users_per_address_30d: int = 0  # recorded, no rule yet: a candidate for my own rule
    gift_card_cents_by_user_24h: int = 0
    blocklisted: frozenset[str] = frozenset()  # "card", "device", "user", "address"


@dataclass(frozen=True)
class Hit:
    rule: str
    decision: Decision
    detail: str


Rule = Callable[[RiskRequest, History], Hit | None]


def blocklist(request: RiskRequest, history: History) -> Hit | None:
    if not history.blocklisted:
        return None
    kinds = ", ".join(sorted(history.blocklisted))
    return Hit("blocklist", "block", f"On the blocklist: {kinds}")


def card_testing(request: RiskRequest, history: History) -> Hit | None:
    """Many cards tried from one device: someone checking which stolen cards work."""
    if history.cards_per_device_1h < CARD_TESTING_CARDS_PER_DEVICE_1H:
        return None
    return Hit(
        "card_testing",
        "block",
        f"{history.cards_per_device_1h} different cards on this device in the last hour",
    )


def shared_card(request: RiskRequest, history: History) -> Hit | None:
    """One card used by several accounts: a stolen card spread over throwaway accounts."""
    if history.users_per_card_24h < SHARED_CARD_USERS_24H:
        return None
    return Hit(
        "shared_card",
        "review",
        f"This card was used by {history.users_per_card_24h} accounts in the last 24 hours",
    )


def card_velocity(request: RiskRequest, history: History) -> Hit | None:
    if history.card_attempts_1h < CARD_ATTEMPTS_1H:
        return None
    return Hit(
        "card_velocity",
        "review",
        f"{history.card_attempts_1h} payment attempts with this card in the last hour",
    )


def new_account_gift_cards(request: RiskRequest, history: History) -> Hit | None:
    """Gift cards are cash to a fraudster, and new accounts have no history to vouch for them."""
    if request.user.account_age_days >= NEW_ACCOUNT_DAYS:
        return None
    if history.gift_card_cents_by_user_24h <= NEW_ACCOUNT_GIFT_CARD_CENTS_24H:
        return None
    return Hit(
        "new_account_gift_cards",
        "review",
        f"${history.gift_card_cents_by_user_24h / 100:,.2f} in gift cards in 24 hours"
        f" from an account {request.user.account_age_days:.1f} days old",
    )


def gift_card_limit(request: RiskRequest, history: History) -> Hit | None:
    if history.gift_card_cents_by_user_24h <= GIFT_CARD_CENTS_24H:
        return None
    return Hit(
        "gift_card_limit",
        "review",
        f"${history.gift_card_cents_by_user_24h / 100:,.2f} in gift cards in 24 hours",
    )


def brand_new_account_big_order(request: RiskRequest, history: History) -> Hit | None:
    if request.user.account_age_days >= BRAND_NEW_ACCOUNT_DAYS:
        return None
    if request.order.card_amount_cents < BRAND_NEW_ACCOUNT_CARD_CENTS:
        return None
    return Hit(
        "brand_new_account_big_order",
        "review",
        f"${request.order.card_amount_cents / 100:,.2f} on a card"
        f" from an account under {BRAND_NEW_ACCOUNT_DAYS} day old",
    )


RULES: tuple[Rule, ...] = (
    blocklist,
    card_testing,
    shared_card,
    card_velocity,
    new_account_gift_cards,
    gift_card_limit,
    brand_new_account_big_order,
)

_SEVERITY: dict[Decision, int] = {"allow": 0, "review": 1, "block": 2}


@dataclass(frozen=True)
class Verdict:
    decision: Decision
    hits: tuple[Hit, ...]

    @property
    def rules_fired(self) -> list[str]:
        return [hit.rule for hit in self.hits]

    @property
    def reasons(self) -> list[Reason]:
        return [Reason(rule=hit.rule, detail=hit.detail) for hit in self.hits]


def evaluate(request: RiskRequest, history: History, rules: tuple[Rule, ...] = RULES) -> Verdict:
    """Run every rule (not just until the first hit: a reviewer wants all the reasons)."""
    hits = tuple(hit for rule in rules if (hit := rule(request, history)) is not None)
    decision: Decision = "allow"
    for hit in hits:
        if _SEVERITY[hit.decision] > _SEVERITY[decision]:
            decision = hit.decision
    return Verdict(decision, hits)
