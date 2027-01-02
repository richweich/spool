"""Customer emails: what each one says, and how it leaves (SMTP). Queued by `orders.settle`
(and `reviews.decide`), sent by store-worker (ADR-0013).

A message is built when it is sent, from the order's snapshot: items at the prices they sold
for, the address as copied at checkout. Nothing it shows can change between queuing and
sending. Everything a customer typed (names, address lines) is HTML-escaped: an address line
is text, not markup.

Locally every message goes to Mailpit, which catches it and sends nothing on.
"""

import asyncio
import smtplib
import uuid
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import date, datetime
from email.message import EmailMessage
from email.utils import format_datetime
from html import escape
from typing import Protocol

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from store_api.models import GiftCard, Order, OrderItem, Product, Shipment, User
from store_api.shipping import COUNTRIES

TAGLINE = "However far apart, still on the same thread."
_COUNTRY_NAMES: dict[str, str] = {country.code: country.name for country in COUNTRIES}
# The web app's light theme (globals.css) and its wordmark (logo.tsx: lowercase, semibold).
# Inline styles only: most mail clients drop <style>.
_INK, _MUTED, _PAPER, _CARD, _LINE = "#2b2523", "#6b5f59", "#fbf6ef", "#fffdf9", "#e6dacb"
_SANS = "-apple-system, 'Segoe UI', Helvetica, Arial, sans-serif"
_SERIF = "Georgia, 'Times New Roman', serif"


class Mailer(Protocol):
    async def send(self, message: EmailMessage) -> None: ...


class SmtpMailer:
    """Plain SMTP, one connection per message. Fine for Mailpit and for our volume; a real
    deployment would add TLS and credentials for its relay."""

    def __init__(self, host: str, port: int, timeout: float) -> None:
        self.host, self.port, self.timeout = host, port, timeout

    async def send(self, message: EmailMessage) -> None:
        await asyncio.to_thread(self._send, message)  # smtplib blocks; keep the event loop free

    def _send(self, message: EmailMessage) -> None:
        with smtplib.SMTP(self.host, self.port, timeout=self.timeout) as smtp:
            smtp.send_message(message)


def order_number(order_id: uuid.UUID) -> str:
    """What the customer sees: the same 8 characters as the thank-you page."""
    return str(order_id)[:8]


def money(cents: int) -> str:
    return f"${cents // 100:,}.{cents % 100:02d}"  # integers only: no float rounding


async def order_confirmation(
    db: AsyncSession, order_id: uuid.UUID, *, sender: str, now: datetime
) -> EmailMessage:
    order, to = (
        await db.execute(
            select(Order, User.email)
            .join(User, User.id == Order.user_id)
            .where(Order.id == order_id)
        )
    ).one()
    items = (
        await db.execute(
            select(
                OrderItem.quantity,
                OrderItem.unit_price_cents,
                Product.title,
                OrderItem.personalization,
            )
            .join(Product, Product.id == OrderItem.product_id)
            .where(OrderItem.order_id == order_id)
            .order_by(Product.title, OrderItem.id)
        )
    ).all()
    shipments = (
        await db.scalars(
            select(Shipment).where(Shipment.order_id == order_id).order_by(Shipment.created_at)
        )
    ).all()
    cards = (await db.scalars(select(GiftCard).where(GiftCard.order_id == order_id))).all()

    number = order_number(order.id)
    placed = f"{order.created_at:%B} {order.created_at.day}, {order.created_at.year}"
    lines = []
    for quantity, price, title, personalization in items:
        lines.append((f"{quantity} x {title}", money(quantity * price)))
        if personalization and personalization.get("engraving"):
            lines.append((f"Engraved: {personalization['engraving']}", ""))
    totals = [("Subtotal", money(order.subtotal_cents))]
    if order.discount_cents:
        totals.append((f"Discount ({order.promo_code})", "-" + money(order.discount_cents)))
    totals.append(("Shipping", money(order.shipping_cents)))
    total = ("Total", money(order.total_cents))
    paid = []  # only when a gift card paid: otherwise the total says it all
    if order.gift_card_cents:
        paid.append(("Paid by gift card", money(order.gift_card_cents)))
        if order.card_amount_cents:
            paid.append(("Paid by card", money(order.card_amount_cents)))
    # Every shipment of an order goes to the one address with the same card (ADR-0019): show
    # it once, with the flowers' day when there are flowers.
    flowers_on = next((s.delivery_date for s in shipments if s.kind == "flowers"), None)
    addresses = [_destination(shipments[0], flowers_on)] if shipments else []

    message = EmailMessage()
    message["Subject"] = f"Your Spool order {number} is confirmed"
    message["From"] = sender
    message["To"] = to
    message["Date"] = format_datetime(now)
    # The same ID on every attempt: a resend after a worker crash is the same message, and
    # clients that de-duplicate by Message-ID (Gmail does) show it once.
    message["Message-ID"] = f"<order-confirmation-{order.id}@spool.test>"
    notes = [_gift_cards_line(cards)] if cards else []
    message.set_content(_text(number, placed, lines, totals, total, paid, addresses, notes))
    message.add_alternative(
        _html(number, placed, lines, totals, total, paid, addresses, notes), subtype="html"
    )
    return message


async def order_not_confirmed(
    db: AsyncSession, order_id: uuid.UUID, *, sender: str, now: datetime
) -> EmailMessage:
    """A review canceled the order (ADR-0029): it won't happen, and nothing was taken. Never why,
    and no word of a review: a fraudster learns nothing, a customer isn't left waiting."""
    order, to = (
        await db.execute(
            select(Order, User.email)
            .join(User, User.id == Order.user_id)
            .where(Order.id == order_id)
        )
    ).one()
    number = order_number(order.id)
    placed = f"{order.created_at:%B} {order.created_at.day}, {order.created_at.year}"
    title = f"We couldn't confirm your Spool order {number}"
    heading = "We couldn't confirm your order."
    said = ["We weren't able to confirm this order, so we've canceled it.", "Nothing was charged."]
    if order.card_amount_cents:
        said.append(
            f"We've released the hold of {money(order.card_amount_cents)} on your card."
            " Your bank may take a few days to remove it."
        )
    if order.gift_card_cents:
        said.append(f"The {money(order.gift_card_cents)} from your gift card is back on it.")

    message = EmailMessage()
    message["Subject"] = title
    message["From"] = sender
    message["To"] = to
    message["Date"] = format_datetime(now)
    message["Message-ID"] = f"<order-not-confirmed-{order.id}@spool.test>"  # like a confirmation
    text = [heading, "", f"Order {number}, placed {placed}.", "", said[0], "", " ".join(said[1:])]
    message.set_content("\n".join([*text, "", TAGLINE, "Spool"]) + "\n")
    body = f"""\
<p style="margin:0 0 24px;color:{_MUTED};font-size:14px;">
Order <span style="font-family:Menlo, Consolas, monospace;">{escape(number)}</span>,
placed {escape(placed)}</p>
<p style="margin:0 0 12px;line-height:1.5;">{escape(said[0])}</p>
<p style="margin:0;line-height:1.5;">{escape(" ".join(said[1:]))}</p>
"""
    message.add_alternative(_page(title=title, heading=heading, body=body), subtype="html")
    return message


def _gift_cards_line(cards: Sequence[GiftCard]) -> str:
    """All of an order's cards go to one person on one day (checkout_api.GiftCardDelivery)."""
    card = cards[0]
    subject = f"Your {len(cards)} gift cards go" if len(cards) > 1 else "Your gift card goes"
    day = card.send_at
    when = "right away" if day <= card.created_at else f"on {day:%B} {day.day}, {day.year}"
    return f"{subject} to {card.recipient_email} {when}."


def gift_card_email(
    card: GiftCard, code: str, *, sender: str, now: datetime, left_cents: int | None = None
) -> EmailMessage:
    """The gift itself, to the recipient: the only place the code is ever written.

    `left_cents` when it is sent again: the code replaces the one they had, and part of the money
    may be spent."""
    amount = money(card.initial_cents).removesuffix(".00")
    title = f"{card.sender_name} sent you a {amount} Spool gift card"
    heading = f"A {amount} gift card, from {card.sender_name}"
    again = None
    if left_cents is not None:
        title = f"A new code for your {amount} Spool gift card"
        heading = f"A new gift card code, from {card.sender_name}"
        again = "This code replaces the one we sent before, which no longer works."
        if left_cents != card.initial_cents:
            again += f" There is {money(left_cents)} left on the card."
    note = card.message.split("\n") if card.message else []
    use = "Enter the code when you check out. It never expires."
    care = "Keep this email: anyone with the code can spend it."

    message = EmailMessage()
    message["Subject"] = title
    message["From"] = sender
    message["To"] = card.recipient_email
    message["Date"] = format_datetime(now)
    # Unlike a confirmation, a new ID every time: a resend has another code, and a mail client
    # that hides duplicates would show the first one, whose code doesn't work.
    message["Message-ID"] = f"<gift-card-{uuid.uuid4()}@spool.test>"
    parts = [f"{title}.", ""]
    if note:
        parts += [*(f"  {line}" for line in note), ""]
    if again:
        parts += [again, ""]
    parts += [f"Your code: {code}", "", use, care, "", TAGLINE, "Spool"]
    message.set_content("\n".join(parts) + "\n")

    quote = ""
    if note:
        quote = (
            f'<p style="margin:20px 0 24px;padding:2px 0 2px 12px;border-left:2px solid {_LINE};'
            f'font-family:{_SERIF};font-style:italic;line-height:1.5;">'
            f"{'<br>'.join(escape(line) for line in note)}</p>"
        )
    replaces = f'<p style="margin:20px 0 0;line-height:1.5;">{escape(again)}</p>' if again else ""
    body = f"""\
{quote}{replaces}
<p style="margin:20px 0 4px;color:{_MUTED};font-size:13px;">Your code</p>
<p style="margin:0 0 24px;padding:14px 8px;background:{_PAPER};border:1px solid {_LINE};
  border-radius:8px;text-align:center;font-size:17px;font-family:Menlo, Consolas, monospace;">
{escape(code)}</p>
<p style="margin:0 0 8px;line-height:1.5;">{use}</p>
<p style="margin:0;color:{_MUTED};font-size:13px;line-height:1.5;">{care}</p>
"""
    message.add_alternative(_page(title=title, heading=heading, body=body), subtype="html")
    return message


@dataclass(frozen=True)
class Destination:
    """Where one shipment goes, as the email shows it."""

    heading: str  # "Shipping to", or "A gift for" when it goes to someone else
    lines: list[str]
    gift_message: str | None = None
    hide_prices: bool = False
    flowers_on: date | None = None


def _destination(shipment: Shipment, flowers_on: date | None) -> Destination:
    city = " ".join(
        part for part in (f"{shipment.city},", shipment.region, shipment.postal_code) if part
    )
    lines = [shipment.recipient_name, shipment.line1, shipment.line2, city]
    lines.append(_COUNTRY_NAMES.get(shipment.country, shipment.country))
    return Destination(
        heading="A gift for" if shipment.is_gift else "Shipping to",
        lines=[line for line in lines if line],
        gift_message=shipment.gift_message,
        hide_prices=shipment.hide_prices,
        flowers_on=flowers_on,
    )


def _flowers_line(day: date) -> str:
    return f"Flowers arrive on {day:%A}, {day:%B} {day.day}, {day.year}."


Row = tuple[str, str]


def _text(
    number: str,
    placed: str,
    lines: list[Row],
    totals: list[Row],
    total: Row,
    paid: list[Row],
    addresses: list[Destination],
    notes: list[str],
) -> str:
    width = max(len(label) for label, _ in [*lines, *totals, total, *paid]) + 4

    def row(label: str, amount: str) -> str:
        return f"{label:<{width}}{amount:>10}".rstrip()

    parts = [
        "Thank you for your order.",
        "",
        f"Order {number}, placed {placed}.",
        "",
        *(row(*line) for line in lines),
        "",
        *(row(*line) for line in totals),
        row(*total),
        *(row(*line) for line in paid),
    ]
    for address in addresses:
        parts += ["", f"{address.heading}:", *address.lines]
        if address.flowers_on:
            parts += ["", _flowers_line(address.flowers_on)]
        if address.gift_message:
            parts += [
                "",
                "Your message:",
                *(f"  {line}" for line in address.gift_message.split("\n")),
            ]
        if address.hide_prices:
            parts += ["", "Prices are left off the packing slip."]
    for note in notes:
        parts += ["", note]
    parts += ["", TAGLINE, "Spool"]
    return "\n".join(parts) + "\n"


def _html(
    number: str,
    placed: str,
    lines: list[Row],
    totals: list[Row],
    total: Row,
    paid: list[Row],
    addresses: list[Destination],
    notes: list[str],
) -> str:
    def row(label: str, amount: str, *, muted: bool = False, strong: bool = False) -> str:
        color = _MUTED if muted else _INK
        weight = "600" if strong else "400"
        pad = "12px 0 0" if strong else "4px 0"
        border = f"border-top:1px solid {_LINE};" if strong else ""
        cell = f"padding:{pad};{border}color:{color};font-weight:{weight};"
        return (
            f'<tr><td style="{cell}">{escape(label)}</td>'
            f'<td style="{cell}text-align:right;white-space:nowrap;">{escape(amount)}</td></tr>'
        )

    def destination(address: Destination) -> str:
        html = (
            f'<p style="margin:24px 0 4px;color:{_MUTED};font-size:13px;">'
            f"{escape(address.heading)}</p>"
            f'<p style="margin:0;line-height:1.5;">'
            f"{'<br>'.join(escape(line) for line in address.lines)}</p>"
        )
        if address.flowers_on:
            html += (
                '<p style="margin:12px 0 0;line-height:1.5;">'
                f"{escape(_flowers_line(address.flowers_on))}</p>"
            )
        if address.gift_message:
            message = "<br>".join(escape(line) for line in address.gift_message.split("\n"))
            html += (
                f'<p style="margin:16px 0 4px;color:{_MUTED};font-size:13px;">Your message</p>'
                f'<p style="margin:0;padding:2px 0 2px 12px;border-left:2px solid {_LINE};'
                f'font-family:{_SERIF};font-style:italic;line-height:1.5;">{message}</p>'
            )
        if address.hide_prices:
            html += (
                f'<p style="margin:12px 0 0;color:{_MUTED};font-size:13px;">'
                "Prices are left off the packing slip.</p>"
            )
        return html

    shipping = "".join(destination(address) for address in addresses)
    shipping += "".join(
        f'<p style="margin:24px 0 0;line-height:1.5;">{escape(note)}</p>' for note in notes
    )
    body = f"""\
<p style="margin:0 0 24px;color:{_MUTED};font-size:14px;">
Order <span style="font-family:Menlo, Consolas, monospace;">{escape(number)}</span>,
placed {escape(placed)}</p>
<table role="presentation" width="100%" cellpadding="0" cellspacing="0" style="font-size:15px;">
{"".join(row(*line, muted=not line[1]) for line in lines)}
<tr><td colspan="2" style="padding:8px 0 0;"></td></tr>
{"".join(row(*line, muted=True) for line in totals)}
<tr><td colspan="2" style="padding:6px 0 0;"></td></tr>
{row(*total, strong=True)}
{'<tr><td colspan="2" style="padding:4px 0 0;"></td></tr>' if paid else ""}
{"".join(row(*line, muted=True) for line in paid)}
</table>
{shipping}
"""
    heading = "Thank you for your order."
    return _page(title=f"Your Spool order {number}", heading=heading, body=body)


def _page(*, title: str, heading: str, body: str) -> str:
    """The frame every email shares. `title` and `heading` are text; `body` is HTML."""
    return f"""\
<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<meta name="color-scheme" content="light">
<title>{escape(title)}</title>
</head>
<body style="margin:0;padding:0;background:{_PAPER};">
<table role="presentation" width="100%" cellpadding="0" cellspacing="0"
  style="background:{_PAPER};">
<tr><td align="center" style="padding:32px 16px;">
<table role="presentation" width="100%" cellpadding="0" cellspacing="0"
  style="max-width:520px;font-family:{_SANS};font-size:15px;color:{_INK};">
<tr><td style="padding:0 0 20px;font-family:{_SERIF};font-size:24px;font-weight:600;
  letter-spacing:-0.01em;color:{_INK};">spool</td></tr>
<tr><td style="background:{_CARD};border:1px solid {_LINE};border-radius:12px;padding:28px;">
<h1 style="margin:0 0 6px;font-family:{_SERIF};font-size:24px;font-weight:600;">
{escape(heading)}</h1>
{body}</td></tr>
<tr><td style="padding:20px 0 0;color:{_MUTED};font-size:13px;font-family:{_SERIF};
  font-style:italic;">{escape(TAGLINE)}</td></tr>
</table>
</td></tr>
</table>
</body>
</html>
"""
