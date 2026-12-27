# ADR-0018: Changing a cart cancels its unpaid order

Date: 2026-12-26. Status: accepted, built the same day.

## Context
An order snapshots the cart at checkout (ADR-0011), and paying it closes the cart. Lines added
after the order was created (another tab, or the back button) were closed with it: not charged,
not in the order, not in any cart. Silently lost.

## Decision
**A live order always matches its cart.** Any change to a cart that has an order not paid yet
(add a line, change a quantity, remove a line, apply or remove a promo code) first cancels that
order, the way checking out again does (ADR-0017): its PaymentIntent is canceled at Stripe if it
has one, and its promo use is given back. Then:
- paying the old order answers `409 order_canceled`, and the customer checks out again with
  the cart as it is now;
- if the PaymentIntent turns out to have succeeded (a lost answer), the change is refused with
  `409 order_paid`, the cart is closed, and the web shows why above the new, empty cart;
- an order in review (S6) can't be canceled: the change is refused (`409 order_in_progress`);
- a change that changes nothing (removing a line that is already gone, removing no promo code)
  keeps the order.

Logging in merges the visitor's cart into the account's (`carts.merge_guest_cart`). If the
account cart has a live order, the merge is skipped: the guest cart and its cookie stay, and it
merges at a later login. A login can't wait on Stripe to cancel a payment.

## Alternatives
- **Paying moves the extra lines into a new cart.** Nothing lost and no web change, but paying
  must diff the cart against the order line by line, which gets fragile once lines carry
  personalization (S3 engraving).
- **Block cart changes while an order waits for payment.** Simple, but a customer who goes back
  from payment to remove something is stuck until the order is canceled.

## Consequences
- Picked A (my recommendation): it reuses checkout's cancel, and what is paid is always what
  the cart shows.
- A cart change can now call Stripe, but only when the cart has an unpaid order with a
  PaymentIntent, i.e. after a failed or abandoned attempt. A Stripe outage then makes that change
  a 503 and nothing changes.
- With 3D Secure open in one tab, changing the cart in another cancels that attempt; the bank
  check then fails and the customer checks out again.
- The web's "Place order" checks out and pays in one click, so in practice this matters for
  orders left behind by an error, a lost answer or an abandoned 3D Secure.
