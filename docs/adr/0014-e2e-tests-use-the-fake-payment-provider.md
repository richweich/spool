# ADR-0014: End-to-end tests use the fake payment provider

Date: 2026-12-26. Status: accepted.

## Context
Playwright tests drive a real browser through the whole store in Compose: sign up, cart,
address, payment, the thank-you page, and the confirmation email in Mailpit. They run on every
PR in CI. The payment step can talk to Stripe's sandbox (Payment Element, test card numbers) or
to the store's fake provider (a "Test card" picker with tokens like `fake_visa`). STOREFRONT
first said "end-to-end with Stripe test cards".

## Decision
The e2e tests run on the fake provider, locally (`make e2e-up`, `make e2e`) and in CI. The
same command raises the per-IP signup limit, since every test signs up its own customer.

## Alternatives
- **Stripe sandbox in CI.** Tests our real browser integration: Stripe.js, the Payment Element
  iframe, ConfirmationToken creation, 3DS handoff. But CI would need sandbox keys as secrets
  and a webhook path in, each run depends on Stripe's servers and network, and Stripe can change
  the Payment Element's markup at any time; all are sources of failures that aren't our bugs.
- **Both: fake in CI, a Stripe-mode spec opt-in locally** (like `make stripe-check`). Possible
  later; not needed for S2.

## Consequences
- Deterministic, fast (about 2 s for both tests), no secrets in CI; flakiness is ours to fix.
- Not covered by any automated test: our Stripe browser code (`StripeCardForm` in
  `payment-step.tsx`). Covered instead by `make stripe-check` (the server side against the real
  sandbox) and manual browser checks with test cards when that code changes.
- The fake provider must keep behaving like Stripe at our API boundary (same statuses, same
  errors); its tests in store-api are what keep that true.
