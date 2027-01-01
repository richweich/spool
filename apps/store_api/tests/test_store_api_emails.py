"""Confirmation emails: queued with the payment, sent by the worker (ADR-0013).

Most tests hand the worker a fake mailer that keeps what it was given (or refuses, like a mail
server that is down). One test sends through real SMTP to a Mailpit container, the same image
Compose runs, and reads the message back from Mailpit's API.
"""

import asyncio
import json
import urllib.request
from collections.abc import Iterator
from datetime import UTC, datetime, timedelta
from email.message import EmailMessage
from typing import Any

import pytest
from conftest import Sql
from fastapi.testclient import TestClient
from test_store_api_addresses import ROSE_ST
from test_store_api_checkout import apply_promo, checkout, customer, save_address
from test_store_api_pay import pay
from test_store_api_webhooks import Clock, intent_event, send, waiting_for_bank, work
from testcontainers.core.container import DockerContainer
from testcontainers.core.wait_strategies import HttpWaitStrategy

from store_api.db import create_engine, create_sessionmaker
from store_api.emails import SmtpMailer
from store_api.settings import Settings
from store_api.worker import MAX_ATTEMPTS, send_next_email

__all__ = ["customer", "waiting_for_bank"]  # fixtures, imported so pytest finds them here too
pytestmark = pytest.mark.integration

MAILPIT_IMAGE = "axllent/mailpit:v1.34.0"  # same as infra/compose/compose.yaml
SENDER = "Spool <orders@spool.test>"


class FakeMailer:
    def __init__(self, *, down: bool = False) -> None:
        self.sent: list[EmailMessage] = []
        self.down = down

    async def send(self, message: EmailMessage) -> None:
        if self.down:
            raise ConnectionRefusedError(61, "Connection refused")
        self.sent.append(message)


def send_emails(settings: Settings, mailer: object, clock: Clock | None = None) -> int:
    """Run the worker's email step until nothing is due; how many emails it handled."""

    async def drain() -> int:
        engine = create_engine(settings)
        handled = 0
        try:
            while await send_next_email(
                create_sessionmaker(engine, settings),
                clock or Clock(datetime.now(UTC)),
                mailer,  # type: ignore[arg-type]  # FakeMailer or SmtpMailer
                SENDER,
            ):
                handled += 1
        finally:
            await engine.dispose()
        return handled

    return asyncio.run(drain())


def paid_order(client: TestClient, address: dict[str, Any] = ROSE_ST) -> str:
    apply_promo(client)
    order_id: str = checkout(client, save_address(client, address)).json()["id"]
    assert pay(client, order_id).json()["status"] == "paid"
    return order_id


def body(message: EmailMessage, subtype: str) -> str:
    part = message.get_body(preferencelist=(subtype,))
    assert part is not None
    return str(part.get_content())


def test_a_paid_order_sends_one_confirmation(
    customer: TestClient, sql: Sql, db_settings: Settings
) -> None:
    order_id = paid_order(customer)
    assert sql("SELECT kind, status FROM emails") == [("order_confirmation", "pending")]

    mailer = FakeMailer()
    assert send_emails(db_settings, mailer) == 1
    [message] = mailer.sent
    assert message["To"] == "alex@example.com"
    assert message["From"] == SENDER
    assert message["Subject"] == f"Your Spool order {order_id[:8]} is confirmed"
    assert message["Message-ID"] == f"<order-confirmation-{order_id}@spool.test>"
    text = body(message, "plain")
    # $40 lamp + 2 x $15 mugs = $70, 25% off = $17.50, Philippines shipping $22: $74.50.
    for expected in [
        "1 x lamp",
        "2 x mug",
        "$30.00",
        "Discount (BIG25)",
        "-$17.50",
        "$22.00",
        "$74.50",
        "Sam Rivera",
        "Quezon City, Metro Manila 1100",
        "Philippines",
    ]:
        assert expected in text, expected
    assert "$74.50" in body(message, "html")

    assert sql("SELECT status, attempts, sent_at IS NOT NULL FROM emails") == [("sent", 1, True)]
    assert send_emails(db_settings, mailer) == 0  # sent once, never again


def test_3d_secure_queues_it_when_the_webhook_pays(
    customer: TestClient, waiting_for_bank: str, sql: Sql, db_settings: Settings
) -> None:
    assert sql("SELECT count(*) FROM emails") == [(0,)]  # not paid yet: nothing to confirm

    send(customer, intent_event("evt_ok", "succeeded", waiting_for_bank))
    send(customer, intent_event("evt_ok_again", "succeeded", waiting_for_bank))
    assert work(db_settings) == 2
    assert sql("SELECT kind, status FROM emails") == [("order_confirmation", "pending")]
    mailer = FakeMailer()
    assert send_emails(db_settings, mailer) == 1
    assert len(mailer.sent) == 1


def test_a_declined_order_sends_nothing(customer: TestClient, sql: Sql) -> None:
    order_id = checkout(customer, save_address(customer)).json()["id"]
    assert pay(customer, order_id, "fake_declined").json()["status"] == "declined"
    assert sql("SELECT count(*) FROM emails") == [(0,)]


def test_the_mail_server_down_means_try_again_later(
    customer: TestClient, sql: Sql, db_settings: Settings
) -> None:
    paid_order(customer)
    now = datetime.now(UTC)
    assert send_emails(db_settings, FakeMailer(down=True), Clock(now)) == 1

    [(status, attempts, error, wait)] = sql(
        "SELECT status, attempts, last_error, send_after - :now FROM emails", {"now": now}
    )
    assert (status, attempts) == ("pending", 1)
    assert "ConnectionRefusedError" in error
    assert wait == timedelta(seconds=2)  # the worker's backoff: 2 s, then 4, 8...
    mailer = FakeMailer()
    assert send_emails(db_settings, mailer, Clock(now)) == 0  # not due yet
    assert send_emails(db_settings, mailer, Clock(now + timedelta(seconds=2))) == 1
    assert sql("SELECT status, attempts, last_error FROM emails") == [("sent", 2, None)]


def test_it_gives_up_after_max_attempts(
    customer: TestClient, sql: Sql, db_settings: Settings
) -> None:
    paid_order(customer)
    later = Clock(datetime.now(UTC))
    for _ in range(MAX_ATTEMPTS):
        assert send_emails(db_settings, FakeMailer(down=True), later) == 1
        later.moment += timedelta(hours=1)
    assert sql("SELECT status, attempts FROM emails") == [("failed", MAX_ATTEMPTS)]


def test_what_the_customer_typed_is_text_not_html(
    customer: TestClient, db_settings: Settings
) -> None:
    paid_order(customer, {**ROSE_ST, "name": "<b>Sam</b> & co", "line2": "<img src=x>"})
    mailer = FakeMailer()
    send_emails(db_settings, mailer)
    html = body(mailer.sent[0], "html")
    assert "&lt;b&gt;Sam&lt;/b&gt; &amp; co" in html
    assert "&lt;img src=x&gt;" in html
    assert "<b>" not in html and "<img" not in html


@pytest.fixture(scope="module")
def mailpit() -> Iterator[DockerContainer]:
    container = (
        DockerContainer(MAILPIT_IMAGE)
        .with_exposed_ports(1025, 8025)
        .waiting_for(HttpWaitStrategy(8025, "/readyz"))
    )
    with container:
        yield container


def get_json(url: str) -> Any:
    with urllib.request.urlopen(url, timeout=5) as response:  # noqa: S310  # always http://, the container
        return json.load(response)


def test_it_arrives_in_mailpit_over_real_smtp(
    customer: TestClient, mailpit: DockerContainer, db_settings: Settings
) -> None:
    order_id = paid_order(customer)
    host = mailpit.get_container_host_ip()
    mailer = SmtpMailer(host, int(mailpit.get_exposed_port(1025)), timeout=10)
    assert send_emails(db_settings, mailer) == 1

    api = f"http://{host}:{mailpit.get_exposed_port(8025)}/api/v1"
    [summary] = get_json(f"{api}/messages")["messages"]
    assert summary["Subject"] == f"Your Spool order {order_id[:8]} is confirmed"
    assert [to["Address"] for to in summary["To"]] == ["alex@example.com"]
    message = get_json(f"{api}/message/{summary['ID']}")
    assert "$74.50" in message["Text"] and "$74.50" in message["HTML"]
