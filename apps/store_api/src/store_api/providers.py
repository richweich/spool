"""Which payment provider this process talks to, from its settings. The API charges cards with it;
the worker cancels the payments of abandoned orders."""

from store_api.payments import FakeProvider, PaymentProvider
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
