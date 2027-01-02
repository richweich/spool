from typing import Literal

from pydantic import SecretStr, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict
from sqlalchemy import URL


class Settings(BaseSettings):
    """Runtime config, read from STORE_API_* environment variables."""

    model_config = SettingsConfigDict(env_prefix="STORE_API_", frozen=True)

    db_host: str
    db_port: int = 5432
    db_name: str = "store"
    db_user: str = "store"
    db_password: SecretStr

    host: str = "127.0.0.1"
    port: int = 8000
    log_level: str = "INFO"
    readiness_timeout_seconds: float = 2.0

    # Sessions (ADR-0002): logged out after this long without a request, and after the absolute
    # lifetime no matter what. Secure cookies need HTTPS; local Compose runs plain HTTP.
    session_idle_timeout_minutes: int = 7 * 24 * 60
    session_absolute_lifetime_minutes: int = 30 * 24 * 60
    cookie_secure: bool = True
    # Key for HMACs of low-entropy identifiers (emails in login_events). No default: a known key
    # would make the hashes reversible. Rotating it breaks joins with older rows.
    identifier_hmac_key: SecretStr

    # Who takes the money: "stripe" (sandbox), or "fake" for tests and local dev without Stripe
    # keys (S7: backfill). No default: a deployment that forgot to choose must fail to start,
    # not accept every card.
    payment_provider: Literal["fake", "stripe"]
    # Sandbox keys only (sk_test_..., pk_test_...): a live key is refused at startup. The
    # publishable key is public (the browser loads Stripe.js with it); the web app reads it from
    # GET /api/payments/config at runtime, so one web build works with any Stripe account.
    stripe_secret_key: SecretStr | None = None
    stripe_publishable_key: str | None = None
    # Signs the events Stripe sends to POST /webhooks/stripe (whsec_...). Locally it comes from
    # `stripe listen --print-secret`; without it the endpoint refuses every event.
    stripe_webhook_secret: SecretStr | None = None

    # Rate limits (fixed windows in Redis). If Redis is unreachable, login, signup and promo
    # checks are allowed (fail open) and counted in ratelimit_unavailable_total.
    redis_url: str = "redis://localhost:6379/0"
    # Short: when Redis is down, rate limiting falls back fast instead of making every login
    # wait for a connection that won't come.
    redis_timeout_seconds: float = 0.25
    login_failures_per_email: int = 5
    login_failures_per_email_window_seconds: int = 15 * 60
    login_attempts_per_ip: int = 30
    login_attempts_per_ip_window_seconds: int = 15 * 60
    signups_per_ip: int = 10
    signups_per_ip_window_seconds: int = 60 * 60
    # Wrong promo codes per IP: guessing codes is an enumeration attack, like guessing logins.
    promo_failures_per_ip: int = 10
    promo_failures_per_ip_window_seconds: int = 15 * 60
    # Wrong gift card codes, per customer, device and IP: a code is money for whoever has it.
    # Counted in each API process while Redis is down, like payment attempts.
    gift_card_failures_per_user: int = 10
    gift_card_failures_per_device: int = 10
    gift_card_failures_per_ip: int = 20
    gift_card_failures_window_seconds: int = 60 * 60
    # Balance checks count whether the code is right or not: a list of stolen codes is all right
    # ones. Their own limit, so a customer who checks often can still pay with the card.
    gift_card_checks_per_device: int = 10
    gift_card_checks_per_ip: int = 30
    gift_card_checks_window_seconds: int = 60 * 60
    # Payment attempts: card testers run many stolen cards through /pay, so every attempt counts,
    # per customer, device and IP. While Redis is down these are counted in each API process
    # instead of being skipped (ADR-0016).
    pay_attempts_per_user: int = 10
    pay_attempts_per_device: int = 10
    pay_attempts_per_ip: int = 30
    pay_attempts_window_seconds: int = 60 * 60
    # An order that isn't paid this long after checkout is ended by the worker (abandoned.py): it
    # holds gift card money and a promo use. Longer than any bank's 3D Secure check takes.
    unpaid_order_timeout_minutes: int = 60
    # X-Forwarded-For entries appended by proxies we control, counted from the right. With one
    # load balancer in front of the web app, the rightmost entry is the client it saw. Entries
    # further left were sent by the client and can be anything.
    trusted_proxy_hops: int = 1

    # store-worker: how long to wait when there is nothing to do, and where /metrics is served.
    worker_poll_seconds: float = 1.0
    worker_metrics_port: int = 9101

    # PayGuard's decision service (S6). Checkout waits at most this long for a decision, then
    # the fallback policy decides (ADR-0028). No URL: every decision is the fallback's.
    payguard_url: str | None = None
    risk_timeout_seconds: float = 0.15

    # store-relay (the outbox relay): Kafka's address, rows per batch, how long to wait for
    # Kafka to confirm a batch, the nap when there is nothing to send, and /metrics. No broker
    # by default: only the relay needs one, and it refuses to start without it.
    kafka_bootstrap_servers: str | None = None
    relay_batch_size: int = 500
    relay_delivery_timeout_seconds: float = 10.0
    relay_poll_seconds: float = 0.2
    relay_metrics_port: int = 9102
    # Published rows are deleted once Kafka has dropped its copy too (the topic keeps 7 days, in
    # create-topics.sh): until then the row is how to check what was sent. Checked this often.
    outbox_retention_days: float = 7.0
    relay_cleanup_interval_seconds: float = 300.0

    # Outgoing email (store-worker only). Defaults fit Mailpit on this machine; Compose points
    # the worker at the mailpit service. A real relay would also need TLS and credentials.
    smtp_host: str = "localhost"
    smtp_port: int = 1025
    smtp_timeout_seconds: float = 10.0
    mail_from: str = "Spool <orders@spool.test>"

    @model_validator(mode="after")
    def _stripe_sandbox_only(self) -> "Settings":
        # Empty counts as unset: Compose passes STORE_STRIPE_SECRET_KEY through even when blank.
        key = self.stripe_secret_key.get_secret_value() if self.stripe_secret_key else None
        key = key or None
        if key is not None and not key.startswith("sk_test_"):
            raise ValueError("stripe_secret_key must be a sandbox key (sk_test_...)")
        if self.payment_provider == "stripe" and key is None:
            raise ValueError("payment_provider=stripe needs stripe_secret_key")
        public = self.stripe_publishable_key or None
        if public is not None and not public.startswith("pk_test_"):
            raise ValueError("stripe_publishable_key must be a sandbox key (pk_test_...)")
        if self.payment_provider == "stripe" and public is None:
            raise ValueError("payment_provider=stripe needs stripe_publishable_key")
        hook = self.stripe_webhook_secret.get_secret_value() if self.stripe_webhook_secret else None
        hook = hook or None
        if hook is not None and not hook.startswith("whsec_"):
            raise ValueError("stripe_webhook_secret must start with whsec_")
        if self.payment_provider == "stripe" and hook is None:
            raise ValueError("payment_provider=stripe needs stripe_webhook_secret")
        return self

    def database_url(self) -> URL:
        # URL.create escapes special characters and masks the password when printed.
        return URL.create(
            "postgresql+asyncpg",
            username=self.db_user,
            password=self.db_password.get_secret_value(),
            host=self.db_host,
            port=self.db_port,
            database=self.db_name,
        )
