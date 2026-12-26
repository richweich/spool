# ADR-0013: Customer emails are queued in Postgres and sent by store-worker

Date: 2026-12-26. Status: accepted.

## Context
A paid order owes the customer a confirmation email (S2's "done when"). Sending email is a
write to another system (an SMTP server) that our database transaction can't include. Two
ways to get it wrong: the order commits and the email is lost (SMTP down, or a crash after the
commit), or the email goes out for a transaction that then rolls back.

An order becomes paid on two paths: `/pay` (no 3D Secure) and the webhook worker (after 3D
Secure). Both go through `orders.settle`.

## Decision
- `orders.settle` inserts an `emails` row (`order_id`, `kind`, status, attempts, `send_after`) in
  the same transaction that marks the order paid. Unique on `(order_id, kind)`: a repeated
  webhook can't queue a second confirmation.
- store-worker sends due emails one at a time (`FOR UPDATE SKIP LOCKED`), with the same backoff
  and attempt limit as webhook events, then marks them `sent` (or `failed` after 10 tries).
- The message is built at send time from the order's snapshot. No address or body is stored in
  `emails`: customer details aren't copied into another table.
- Plain `smtplib` in a thread, no new dependency. Locally it all goes to Mailpit.
- Delivery is **at least once**: a crash after SMTP accepted the message but before the commit
  sends it again. The Message-ID is stable, so clients that de-duplicate show it once.

## Alternatives
- **Send at the end of `/pay`, after the commit.** Least code and instant. But an SMTP failure
  or a crash right after the commit loses the email with no record that it was owed; every
  payment waits on the mail server; and the webhook path needs its own copy.
- **Send before the commit.** Worse: a rollback after sending confirms an order that doesn't
  exist.
- **Wait for the S5 outbox and Kafka, and have an email consumer.** The right shape once events
  exist, but S2 needs email now. The `emails` table is the same pattern at a smaller scale; S5
  can feed it from events without changing how sending works.
- **A hosted email API with its own idempotency key** (removes duplicates). Out of scope: local
  first, nothing really sent.

## Consequences
- The email follows the payment exactly: paid means queued, rolled back means nothing to send.
- A customer can, rarely, get the same confirmation twice. Accepted: a duplicate is harmless; a
  missing one becomes a support ticket.
- The worker holds the row lock during the SMTP call (10 s timeout at most).
- Sent rows accumulate; a cleanup job can come with the other worker housekeeping.
- New kinds (gift card delivery in S4) add a value to `EMAIL_KINDS` and a builder in `emails.py`.
