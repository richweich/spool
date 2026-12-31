# ADR-0021: A gift card's code is made when its email is sent

Date: 2026-12-28. Status: accepted, built in the same PR.

## Context
An e-gift card's code is money: whoever has it can spend it. We store only its hash, like a
session token. But the code has to be emailed, possibly weeks after payment (a chosen send date)
and possibly more than once (the mail server is down, the worker crashes). A hash can't be
turned back into a code, so the readable code has to come from somewhere at that moment.

## Decision
The worker makes the code when it sends the email. After the mail server accepts the message, it
stores the code's SHA-256 and last 4 characters in the same transaction that marks the email
sent. Every attempt makes a new code. Until then the card is `scheduled` and has none.

- Plain SHA-256 is enough: a code has about 78 random bits, so it can't be guessed from its hash.
- Gift card emails get a **new Message-ID on every attempt**, unlike confirmations (ADR-0013).
  A resend carries a different code, and a mail client that hides repeated IDs would show the
  first email, whose code doesn't work.
- They use the same `emails` queue, with `send_after` set to the chosen day.

## Alternatives
- **Make the code at payment, keep it encrypted until sent.** Every retry sends the same code, so
  a duplicate email is harmless. But every unsent card is a spendable code in our database for
  up to a year, and a stolen dump plus the key is money.

## Consequences
- The trade-off I stated: **A, no spendable codes in our database.**
- If an email arrived but we never heard so (a timeout, a crash before the commit), a second one
  follows with another code, and the first one's never works. The newest email always does. The
  recipient may try the old one first and see "not found".
- Nobody can look up a code, support and the buyer included. Someone who lost the email would
  need a resend, which makes a new code and must retire the old one.
  Built 2026-12-31: an admin asks for it, it goes to the original address only, and the old code
  works until the mail server has taken the new one.
- A code can still leak through the mailbox it was sent to, or Mailpit locally.
