# Storefront ("Spool") — design

**Spool** is a gift
shop for **long-distance relationships**: keepsakes, voice-message plushies, flowers, distance
lamps, and e-gift cards, sent to someone far away. It's a fictional demo store running on Stripe's
sandbox, and the site says so in a banner.

> **Scope note (ADR-0009):** this is the full design. Some parts wait until after M2: `/buy-now`,
> the tracking page and shipped/delivered emails, split pairs, voice messages, admin pages beyond
> the review queue, and the care package subscription. `docs/ROADMAP.md` lists them.

**The name:** a spool of thread lets out more line the farther apart two people are, but the
thread never breaks. Visual idea: a single thread unwinding from a spool and looping to a second
point. Tagline idea: *"However far apart, still on the same thread."*

It is the **product** that PayGuard protects and the **source of all PayGuard's data**: real
checkouts, logins, payments, gifts, declines, and chargebacks, driven by a traffic simulator.

Keep it small. Every feature earns its place by creating a fraud signal, a decision point, or a
label. Features marked *(optional)* are the first to cut if time runs short.

## 1. Product

### Catalog (about 25 products)
| Category | Examples | Price | Fulfillment | Fraud profile |
|---|---|---|---|---|
| Keepsakes | Matching couple keychains, engraved bracelets, "open when" letter sets | $15–$90 | Shipped | Low: personalized, hard to resell |
| Voice plushies | Animals with a built-in recorder (bear, otter, capybara, cat) | $30–$55 | Shipped | Low: personalized |
| Distance lamps | Pair of touch lamps that light up each other's lamp over Wi-Fi | $120–$220 | Shipped | **High:** expensive, resellable |
| Flowers | Bouquets and potted plants with a chosen delivery date | $45–$140 | Local partner delivery (simulated) | Medium: perishable, low resale |
| Care packages | Snack and comfort boxes | $35–$80 | Shipped | Medium |
| **E-gift cards** | Spool gift cards, $10–$200, emailed to the recipient | $10–$200 | Digital, instant | **Very high:** the top target for stolen cards |

### Features
- **Cart:** add, change quantity, remove. Guest carts merge at login. Checkout requires an account.
  "Buy now" checks out a one-item cart.
- **Send as a gift:** at checkout, ship to yourself or to someone else anywhere in the supported
  countries: recipient name, address, a gift message, "hide prices" on the packing slip, and a
  delivery date for flowers.
- **One for me, one for you** *(optional)*: paired items (keychains, distance lamps) can split:
  one half ships to you, the other to your partner. An order has up to **two shipments**.
- **Personalization:** engraving text on keepsakes; a **recorded voice message** (up to 30
  seconds, recorded in the browser) for plushies.
- **E-gift cards:** buy one for someone's email, with a message and send date. Redeem a code at
  checkout to pay all or part of an order. Check a code's balance.
- **Order tracking:** shipped/delivered status per shipment (simulated by the worker).
- **Monthly care package subscription** *(optional, last)*.
- **Admin console:** fraud review queue, orders, shipments, gift cards, user timelines, and a
  PayGuard model-health page.

**Users:**
| Role | Can do |
|---|---|
| Visitor | Browse, build a guest cart, check a gift card balance |
| Customer | Sign up, buy, send gifts, redeem gift cards, save addresses, track orders |
| Admin (analyst) | Review held orders, approve/reject, void gift cards, view users/orders/shipments, view model health |

### Why this theme is good for fraud detection
In most stores, "billing country ≠ shipping country" and "shipping to someone else" are strong
fraud signals. **Here they're normal**: that's what long-distance couples do. A naive rule blocks
your best customers. The model has to learn subtler signals: is this the same recipient address
the user always sends to? Is this address used by many unrelated accounts? Is the account new
and buying the most resellable things? That makes for a much better interview story than an
easy dataset.

It also comes with a natural, recurring **seasonal drift**: Valentine's Day, anniversaries, and
holidays change legit behavior sharply every year.

## 2. Stack
| Layer | Choice | Why |
|---|---|---|
| Frontend | **Next.js 16** (App Router, TypeScript strict) | Industry standard React framework; server rendering for catalog pages |
| UI | Tailwind CSS + shadcn/ui | Clean, accessible components without designing from scratch |
| API client | Types generated from FastAPI's OpenAPI schema (`openapi-typescript` + `openapi-fetch`) | One source of truth; frontend breaks at compile time when the API changes |
| Backend | **FastAPI** + Pydantic v2 | Same language as the ML platform; automatic OpenAPI docs |
| Database access | SQLAlchemy 2.0 (async) + Alembic | Standard ORM; migrations in git |
| Database | **Postgres**, database `store` | System of record. Separate from PayGuard's database |
| Payments | **Stripe sandbox**, Payment Element + ConfirmationTokens | Real payment flow; card data never touches our servers |
| Background work | `store-worker` (same codebase) | Outbox relay, webhooks, fulfillment simulation, gift card delivery, emails |
| Cache / rate limits | Redis | Login, pay, and gift-card balance rate limits |
| Events | Kafka `store.events` via a transactional outbox | Feeds PayGuard and the lakehouse |
| Files | Object store (SeaweedFS → S3), presigned upload/download URLs | Voice messages, product images |
| Email | **Mailpit** locally (catches all mail in a web UI) | Order confirmations, gift card emails, "we couldn't confirm your order" after a review cancels one, shipping updates; nothing is really sent |
| Audio | Browser `MediaRecorder` to record; `ffprobe` in the worker to check length and format | Voice messages |
| Tests | pytest, Vitest, **Playwright** (end to end on the fake payment provider, ADR-0014; Stripe covered by `make stripe-check`) | |
| Local dev | Compose profile `store`; Stripe CLI forwards webhooks | |

**Rule: Next.js is the frontend only.** No database access, business logic, or payment calls in
Next.js route handlers or server actions. The browser reaches FastAPI through a Next.js proxy (`src/proxy.ts`)
(`/api/*` → FastAPI), so everything is same-origin and cookies just work. One backend, not two.

**Out of scope (ADR-0010):** real tax calculation (production would use Stripe Tax),
address verification (production would use an address API), real carriers, content moderation of
voice messages.

## 3. System design

```
 Browser ──► Next.js (web) ──/api/* proxy────► store-api (FastAPI) ──► Postgres (store)
    │                                              │   │   │
    │ Stripe.js / Payment Element                  │   │   ├──► Redis (rate limits)
    │ MediaRecorder ──presigned upload──► object store  │   └──► object store (voice messages)
    ▼                                              │   │
  Stripe ◄──── create/confirm/capture/cancel ──────┘   │ POST /decide (sync, ~150 ms timeout)
    │                                                  ▼
    │ webhooks                                   PayGuard decision service
    ▼                                            (rules + model; features from Redis)
 store-api /webhooks/stripe ──► Postgres                 ▲
                                    │ outbox table        │ features
                                    ▼                     │
   Mailpit ◄── emails ── store-worker ──► Kafka store.events ──► feature-processor ──► Redis
                          │ (fulfillment sim,       │
                          │  gift card delivery)    └──► lakehouse raw.store_events (Spark)

 Simulator (bots) ──► same public API as the browser
 Simulator ──► Kafka labels.chargebacks (delayed, plays the card network)
```

**Service boundaries:**
- The **store** owns users, carts, orders, payments, shipments, gift cards. It asks PayGuard for a
  decision and enforces it.
- **PayGuard** owns rules, models, features, and decisions. It never writes to the store database.
- They talk through **one synchronous call** (`POST /decide`) and **events** (Kafka).

**Why the outbox pattern:** saving an order and publishing an event are two systems. Write to
Postgres and then Kafka is down → event lost. Publish first and the DB write fails → PayGuard sees
an order that doesn't exist. So the API writes the event to `outbox_events` **in the same database
transaction** as the order; the worker publishes and marks rows sent. At-least-once; consumers
dedupe on `event_id`.

## 4. Checkout and the risk decision

1. **Cart checkout** `POST /cart/checkout` with the shipping plan:
   - ship to me, or **send as a gift** (recipient name, address, gift message, hide prices).
     The recipient's address is saved in the buyer's address book like any other, so a partner
     abroad is picked again next time and every order to them shares one `address_hash`
     (recipient history, the core legit signal). The shipment copies `is_gift`, the message
     and `hide_prices`. Messages are cleaned on the way in (`text.clean_text`: NFC, at most 250
     characters and 6 lines, no control characters or bidirectional overrides, emoji kept),
     stored as typed and escaped wherever shown;
   - for split pairs, which items go to which of the two addresses;
   - flower delivery date; gift card recipient email, sender's name and send date.
   The order splits into deliveries (ADR-0019): flowers in their own shipment, delivered by a
   local florist on the chosen date, everything else in a parcel, each at the flat price. The
   quote returns the flower window for the address (earliest 1-2 days ahead, no Sundays where
   florists close, up to 60 days); checkout checks the chosen date again.
   The server validates countries, dates, and personalization, computes **shipping, discounts,
   and totals itself** (never from the client), and snapshots everything into an order with line
   items and shipments, in `pending_payment`. The client sends the total it was quoted; if the
   server's differs (a price changed, a promo code ran out), checkout refuses with
   `total_changed` instead of charging an amount the customer never saw. A promo code's use is
   **reserved** here and given back if the order is canceled or declined.
   The cart **stays `open`** until an order is paid (ADR-0011): each order is one attempt, and a
   declined customer keeps their basket. Checking out again cancels the cart's order that isn't
   paid yet (`pending_payment`, or `requires_action` for an abandoned 3D Secure) first; an order
   in review or paid is not replaced. If that order has a PaymentIntent, it is **canceled at
   Stripe first** (ADR-0017): its answer may have been lost after the card was charged. Once
   canceled it can never be charged; if Stripe says it already succeeded, the order is marked
   paid and checkout answers `409 order_paid` (the web shows that order's thank-you page)
   instead of charging a second card. If Stripe doesn't answer, checkout is a 503 and nothing
   is replaced.
   Changing the cart (lines, quantities, promo code) cancels an unpaid order the same way, so
   a live order always matches its cart (ADR-0018); an order in review refuses the change.
2. **Gift card redemption** (optional, ADR-0023): the code goes with the quote, which shows what it
   covers, and with checkout, which **reserves** that amount in the order's own transaction. It is
   spent when the order is paid and given back when the order fails or is replaced. It can't pay
   for other gift cards, and leaves the payment card either nothing or at least $0.50 (Stripe's
   minimum). If it covers the total, `/pay` needs no card (still goes through `/decide`).
3. The browser shows the Payment Element for the remaining amount (deferred mode), with the
   publishable key from `GET /api/payments/config` (read at runtime, not baked into the build).
   Cards only, Link off: the card the store records (brand, country, fingerprint) is the card
   typed here, not a wallet's funding source.
4. On submit, Stripe.js creates a **ConfirmationToken**. Card details go to Stripe, not to us.
5. `POST /orders/{id}/pay {confirmation_token}` — the store API:
   1. Rate-limits attempts by user, device, and IP (10, 10, 30 per hour). While Redis is down
      each API process counts in memory instead of skipping the check (ADR-0016).
   2. Reads the token's `payment_method_preview` (brand, country, funding, fingerprint; no card
      number) and builds the **risk request** (§7).
   3. Calls PayGuard `POST /decide` with a ~150 ms timeout.
   4. Acts on the decision:

| Decision | Store action | Customer sees |
|---|---|---|
| `allow` | Confirm the PaymentIntent (automatic capture). Spend the reserved gift card balance. Release shipments; issue e-gift cards | "Order placed" + confirmation email |
| `review` | Confirm with `capture_method=manual` (authorized, not captured; `payments.status = authorized`). Order `in_review`, cart closed. Shipments `on_hold`; gift card money stays reserved; **e-gift cards not issued**; no email yet | "We're confirming your order", and the amount held on the card |
| `block` | No PaymentIntent. Release the gift card reservation | Generic decline message |
| PayGuard timeout / error | **Fallback policy** (ADR-0028): allow a card payment of $40 or less that buys no gift cards, otherwise review; never block. Recorded with `fallback_used` | Same as the chosen path |

Confirming is two Stripe calls (ADR-0015): the order's one PaymentIntent is created and saved
(`payments.status = pending`) after the decision, then confirmed with the token. A retry, with
the same card or another, confirms the same intent. Every confirm sets `capture_method`:
`manual` for `review` (the money is held, `requires_capture`), `automatic_async` otherwise, so
each card is charged under its own decision. Stripe changes `capture_method` only before a card
is confirmed or after a decline: while an earlier attempt waits for 3D Secure, the confirm is
refused and that attempt is reported (the customer finishes its 3D Secure; the new card is never
charged). A hold lasts 7 days for an online card; uncaptured, Stripe releases it and the intent
becomes `canceled`. A `block` on a retry cancels the intent an earlier attempt created.

6. 3D Secure → `requires_action`; the browser completes it (`stripe.handleNextAction`); the
   `payment_intent.succeeded` / `payment_failed` webhook finalizes the order. A held payment
   (review) sends `payment_intent.amount_capturable_updated` instead, which puts the order
   `in_review`.
7. **Review** (`reviews.py`, `POST /api/admin/reviews/{order_id}/decision`): approve → capture,
   and the order is paid as usual (email, shipments released, e-gift cards scheduled, gift card
   money spent); only `payment.captured` is published, the hold was news already. Reject →
   release the hold, and the order is canceled and gives everything back; the cart stays closed.
   Both write the `reviews` row, an `audit_log` entry and `review.decided`. A person's reject
   also blocks what they ticked (card and account ticked by default, device and address not):
   a `blocklist` row, an audit entry and a `blocklist.changed` event each (ADR-0031). A review that ends
   canceled emails the customer "we couldn't confirm your order, nothing was charged", with the
   hold released (and gift card money back); never why, and no word of a review. The provider
   has the last word: an approve whose hold ran out cancels the order, a reject of money already
   taken leaves it paid (a refund gives it back). **Deadline** (ADR-0029): nobody decides within 6 days
   (`decide_by`), and the worker rejects it itself, a day before the 7-day hold would run out,
   with no reviewer on the event. `store_worker_reviews_due_soon` counts reviews a day from it,
   for the alert. So the queue has an SLA and an "oldest open review" panel. Flowers with a near
   delivery date are sorted first.
8. Webhooks (`payment_intent.*`, `charge.dispute.*`, `refund.created`) are verified, stored
   by Stripe event ID (idempotent), and processed by the worker. A dispute makes a paid order
   `disputed`: it **voids the unspent balance** of the gift cards it bought (ADR-0024) and cancels
   shipments that haven't left. The dispute's status decides, not the event's name: a bank's
   inquiry (`warning_...`) changes nothing until it becomes a real dispute. Winning a dispute undoes
   nothing by itself. **Refunds** (ADR-0030), made in Stripe's Dashboard for now: each
   `refund.created` is stored once in `refunds`, by Stripe's refund ID. Once they add up to what
   was taken, the order is `refunded` and undone like a dispute (gift cards voided, boxes that
   haven't left canceled); before that it is only `partially_refunded` (goodwill: late flowers,
   a chipped lamp). A dispute after a full refund, or a refund of money never taken, is a
   conflict for a person.
   `POST /webhooks/stripe` (outside `/api`) checks the signature with a 5-minute replay window,
   stores the event in `webhook_events` (a repeat is a no-op) and answers 200 at once;
   `store-worker` applies it (`FOR UPDATE SKIP LOCKED`, one event per transaction, backoff
   when the payment isn't committed yet, `failed` after 10 attempts or on a contradiction).

**Order states:**
```
pending_payment ─► requires_action ─► paid
       │                 │
       ├────► in_review ─┼─► paid (approved, captured)
       │                 └─► canceled (rejected by a person, or at the 6-day deadline)
       ├────► declined (blocked, or card declined)
       └────► canceled (replaced by a new checkout, or not paid by `pay_by`; also from
                        requires_action, ADR-0017)
paid ─► partially_refunded ─► refunded | disputed
paid ─► refunded | disputed          (refunded: never disputed after, that's for a person)
```
**Abandoned orders** (`abandoned.py`): nothing tells us that a customer left, so checkout gives every
order a deadline, `pay_by` (an hour, `STORE_UNPAID_ORDER_TIMEOUT_MINUTES`). After it the worker
cancels the payment at Stripe, then the order, which gives back gift card money, promo use and
shipments; the cart stays open. If Stripe says the payment went through, the order is paid instead.
If Stripe doesn't answer, nothing changes and the worker tries again in 5 minutes, without limit.

**Shipment states** (`shipments.ALLOWED`; anything else is refused):
```
pending ─► processing ─► shipped ─► delivered
 │  ▲           └────► canceled
 │  │ approved: back in line, due now
 ├─► on_hold ─► canceled (rejected)
 └─► canceled
```
A box can be canceled until it ships; after that, money goes back through the order. Flowers take
the same path ("shipped": the florist's van left).

The worker decides when to move (`fulfillment.py`), on the injected clock. Paying the order makes
its shipments due (`next_move_at`); an unpaid order's never are, and a declined or replaced
order's are canceled. A parcel is packed for a day, then takes the country's `transit_days`;
flowers go out at 08:00 UTC on their date and arrive at 12:00. Each move is stamped with the time
it was due, not when the worker got to it (ADR-0020), so the history is the same at any replay
speed.
E-gift cards aren't shipped: a cart with nothing else needs no address and pays no shipping. An
order's cards all go to one person. Promo codes don't apply to them (25% off a $200 card would be
$50 for free).

**Gift card states:** `pending` (order unpaid or in review) → `scheduled` → `issued`, or `canceled`
with its order, or by a void before it was sent. How much of an issued card is used or voided is in
the ledger, not in its status. A voided card has `voided_at`: orders that hold its money may still be
paid, and what they give back is voided too (ADR-0024).

## 5. Simulator and simulated time
There are no real customers, so a simulator drives the store through its **public API**, the same
way a browser does.

### Personas
| Persona | Behavior | Why it's there |
|---|---|---|
| **Long-distance partner** (core legit) | Sends gifts to the same partner address abroad every few weeks; card country ≠ ship country; spikes before anniversaries and Valentine's | The normal case looks "risky" → model must learn **recipient history** |
| Occasional gifter | Domestic birthday gifts, mostly flowers and keepsakes | Bulk legit traffic |
| Self-buyer with split pair | Buys a keychain or lamp pair, splits shipping between two addresses | Legit two-destination orders |
| Last-minute rusher | New account days before Valentine's, express flowers + lamp abroad | Legit but looks like fraud → **false positives** |
| Gift card shopper | Buys a $25–$50 e-gift card for a friend, maybe twice a year | Legit gift card use |
| **Card tester** | One device, many cards, $10 e-gift cards, mostly declined | Classic card testing |
| **Gift card cash-out** | New account, stolen card, max-value e-gift cards to throwaway emails, minutes after signup | The top real-world threat for this store |
| **Reshipper** | High-value distance lamps shipped to forwarding addresses **reused across many accounts** | Address-reuse signal |
| **Account takeover** | Old account: new device and country, password change, new address, buys lamps or gift cards | ATO |
| **Code guesser** | Hammers the gift card balance endpoint with guessed codes | Enumeration attack (caught by rate limits, not the model) |
| **"Item not received"** | Legit-looking order, disputes it after delivery | Friendly fraud → noisy labels |

Legit shoppers browse, add and remove items, and sometimes abandon carts. Fraudsters fill carts
with resellable items fast. Cart behavior is itself a signal.

### Drift scenarios (`scenarios/*.yaml`)
| Scenario | What changes | Type | Right response |
|---|---|---|---|
| `valentines_season` | Legit volume ×4, more international, express, new accounts | Covariate drift | **Don't panic.** Watch performance; review capacity matters |
| `gift_card_ring` | A new cash-out ring using a pattern the model hasn't seen | Concept drift | Retrain |
| `reship_hub_shift` | Reshippers move to new forwarding addresses and countries | Concept drift | Retrain; rules on address reuse |
| `schema_break` | The web client stops sending `seconds_on_checkout` | Data quality bug | Fix the client; **never retrain** |

### Signals the simulator controls
In `SIMULATION_MODE` only, the API trusts `X-Sim-Device-Id` and `X-Sim-Client-IP` so bots can
have many devices and IPs. Browsers get a device-ID cookie and their real IP. Persona labels are
**never** sent to the store or PayGuard.

### Ground truth and labels
- The simulator records which orders were fraud (`sim_truth`, in the lakehouse), for evaluation
  and label generation only. The model never sees it.
- For fraudulent paid orders, the simulator publishes chargebacks to `labels.chargebacks` after a
  random delay in simulated days (playing the card network). Gift card fraud is often discovered
  only after the codes are spent.
- Friendly-fraud disputes on legit orders make labels noisy, as in real life.

### Payment providers and volume
Stripe's sandbox allows about 25 requests per second, so live traffic is capped at a few orders
per second. Payment code sits behind a `PaymentProvider` interface:
- **`StripeProvider`**: real sandbox; live demos at about 1 order per second. Bots pay with
  server-side **test ConfirmationTokens** from Stripe's test helper.
- **`FakeProvider`**: in-process, same interface; simulates approvals, declines, and 3DS. Used for
  **backfill**: generating months of history quickly.

### Time
The store reads time from an injected `Clock`: the wall clock normally, the **sim clock** in
simulation (ARCHITECTURE.md → Simulated time).
- **Backfill mode:** FakeProvider, as fast as possible; about **400 simulated days** so the history
  contains one full Valentine's season to learn from and another for the drift drill.
- **Live demo mode:** StripeProvider, accelerated clock (e.g. 1 simulated day = 10 minutes).
Every event carries `event_time` from the Clock. Delivery dates, transit times, and gift card send
dates all use it too.

## 6. Data model (store database)
| Table | Key columns | Notes |
|---|---|---|
| `users` | id, email, password_hash (argon2), created_at, role, status | |
| `sessions` | id (hashed), user_id, device_id, ip, created_at, expires_at | httpOnly cookie |
| `devices` | id (SHA-256 of the cookie), first_seen, last_seen, user_agent | Device-ID cookie or sim header; row written on signup, login, orders (not every visit) |
| `login_events` | kind (signup/login), success, failure_reason, user_id, email_hmac, device_id, ip, event_time | ATO and credential-stuffing signals; 429s not recorded; event_time from the Clock (ADR-0006) |
| `products` | id, slug, title, description, category, price_cents, is_pair, personalization (`none`/`engraving`/`voice`), fulfillment (`ship`/`flowers`/`digital`), image, active | Rows come from `store-api-seed` (upsert by slug from `catalog.py`); never deleted, only deactivated |
| `addresses` | id, user_id, name, line1, line2, city, region, postal_code, country, normalized_hash, created_at | Saved addresses; `normalized_hash` powers address-reuse features |
| `carts` | id, user_id (nullable), guest_token_hash, status, promo_code, created_at, updated_at | One open cart per user or guest |
| `cart_items` | cart_id, product_id, quantity, personalization (JSON: `{"engraving": "..."}` or NULL), added_at | One line per product and personalization |
| `voice_messages` | id, user_id, object_key, duration_s, content_type, status (`uploaded`/`valid`/`rejected`) | Checked by the worker |
| `orders` | id, user_id, cart_id, subtotal_cents, shipping_cents, discount_cents, gift_card_cents, total_cents, card_amount_cents, currency, status, is_gift, promo_code, device_id, ip, created_at, pay_by | `pay_by` is the worker's queue of unpaid orders |
| `order_items` | id, order_id, product_id, quantity, unit_price_cents, personalization, shipment_id | Price and engraving snapshot |
| `shipments` | id, order_id, recipient_name, address (snapshot), address_hash, country, shipping_cents, kind (`parcel`/`flowers`), delivery_date (flowers only), is_gift, gift_message, hide_prices, status, next_move_at, shipped_at, delivered_at | Up to two per order (ADR-0019). `next_move_at` is the worker's queue. Items reach their shipment by a composite FK, so a shipment always belongs to the item's own order |
| `gift_cards` | id, order_id, initial_cents, status (`pending`/`scheduled`/`issued`/`canceled`), recipient_email, sender_name, message, send_at, issued_at, voided_at, code_hash, code_last4 | One row per card. No code until its email is sent, then only the hash (ADR-0021). No balance column: it is the sum of the ledger |
| `gift_card_ledger` | id, gift_card_id, order_id, kind (`issue`/`reserve`/`release`/`spend`/`void`), amount_cents (signed), at | Balance = sum of the entries. Append-only, enforced by a trigger. A paid order releases its hold and spends the same amount in one transaction |
| `gift_card_lookups` | id, event_time, source (`balance`/`checkout`), gift_card_id (null: wrong code), user_id, device_id, ip | Every balance check, and wrong codes at checkout. What was typed isn't stored; 429s not recorded |
| `payments` | id, order_id (unique), provider, provider_payment_id, status, amount_cents, currency, card_brand, card_country, card_funding, card_fingerprint_hash, decline_code, created_at, captured_at | No card numbers, ever. One per order: a declined order is never retried, the customer checks out again (ADR-0011). Fingerprint stored as a keyed hash. `decline_code` is never shown to the customer |
| `refunds` | id, payment_id, provider_refund_id (unique), amount_cents, reason (Stripe's: `requested_by_customer`/`duplicate`/`fraudulent`), created_at | One per refund at Stripe, from `refund.created` (ADR-0030). Their sum against the payment decides `partially_refunded` or `refunded` |
| `risk_decisions` | order_id, decision, score, rules_fired, reasons, model_version, latency_ms, fallback_used | What PayGuard returned |
| `reviews` | order_id, opened_at, decide_by, decision (`approve`/`reject`, null while open), decided_by (null: the store, at the deadline), decided_at | One per order held for review. `decide_by` is the worker's queue (ADR-0029). The note is in `audit_log`. `assigned_to` comes with the admin pages |
| `promo_codes` | code, percent_off, max_uses, used, valid_from, valid_to | |
| `subscriptions` *(optional)* | id, user_id, provider_subscription_id, address_id, status, current_period_end | Monthly care package |
| `webhook_events` | provider_event_id (unique), type, payload, processed_at | Idempotency |
| `outbox_events` | id, event_id, topic, key, value, created_at, published_at | Transactional outbox (`outbox.py`): written in the same transaction as the change. `value` is the whole message, `key` the partition key (user hash, or device hash without an account; `kind:hash` on `store.blocklist`). After a failed send, later rows with the same key go again after it. `store-relay` publishes rows with no `published_at` in `id` order and marks them once Kafka confirms (ADR-0026), then deletes them after the topic's 7-day retention |
| `audit_log` | id, at, actor_id, action (`gift_card.void`/`gift_card.resend`/`review.approve`/`review.reject`/`blocklist.add`/`blocklist.remove`), target_id, note | Admin actions, written with the change. Append-only, enforced by a trigger |
| `blocklist` | id, kind (`card`/`device`/`user`/`address`), value_hash, order_id, added_by, added_at, removed_at, removed_by | What PayGuard blocks, as the hashes in the risk request (ADR-0031). The source of truth for PayGuard's Redis copy. One active row per kind and hash; a removal keeps the row |

## 7. Risk request contract (store → PayGuard)
```json
POST /decide
{
  "schema_version": 1,
  "request_id": "uuid",
  "event_time": "2027-02-11T18:22:05Z",
  "order": {"id": "ord_123", "total_cents": 26400, "card_amount_cents": 26400, "currency": "usd",
            "item_count": 3, "max_item_price_cents": 18900,
            "categories": ["distance-lamps", "flowers"],
            "gift_card_cents_bought": 0, "gift_card_cents_redeemed": 0,
            "has_personalization": false, "promo_code_used": false},
  "cart": {"age_seconds": 41},
  "shipping": {"is_gift": true, "shipment_count": 1, "ship_countries": ["PH"],
               "address_hash": "…", "recipient_seen_before_by_user": false,
               "address_saved_days_ago": 0, "delivery_date_days_out": 3},
  "user": {"id_hash": "…", "account_age_days": 0.02, "email_domain_type": "disposable",
           "prior_paid_orders": 0, "prior_disputes": 0},
  "device": {"id_hash": "…", "ip_hash": "…", "ip_country": "US", "user_agent_family": "Chrome"},
  "card": {"fingerprint_hash": "…", "brand": "visa", "country": "US", "funding": "prepaid"},
  "session": {"seconds_on_checkout": 3.1, "logins_last_hour": 1, "address_added_last_day": true}
}

200 OK
{
  "decision": "review",
  "score": null,
  "rules_fired": ["new_account_gift_cards"],
  "reasons": [{"rule": "new_account_gift_cards",
               "detail": "$150.00 in gift cards in 24 hours from an account 0.0 days old"}],
  "model_version": "rules/1",
  "latency_ms": 1.2
}
```
- The contract is `payguard.common.risk` (`RiskRequest`, `RiskDecision`), strict both ways.
  `score` is `null` and `model_version` is `rules/1` until a model scores (Phase 2). `card` is
  `null` when gift card balance pays everything; `ip_country` is `null` until IPs are looked up.
- `503` means PayGuard couldn't decide (its Redis didn't answer): the store's fallback applies.
- IDs, addresses, and emails are **hashed** before they leave the store. Names, messages, and
  voice recordings never leave.
- PayGuard adds history features from Redis: velocity per card, device, IP, user, **and address**
  (e.g. distinct accounts shipping to this address in 30 days), plus gift card purchase velocity.
  The current request is included even though its event hasn't been processed yet. In v0 the
  decision service records each request itself (ADR-0027); Phase 3's feature processor takes over.
- Decision service = hard rules first (blocklists, velocity caps, gift card limits for new
  accounts), then model thresholds. Before a model exists, rules alone decide (realistic cold start).

## 8. API
All under `/api`. JSON. Cookie session auth. State-changing requests need a CSRF token.
Errors: `{"error": {"code": "...", "message": "..."}}`, for every error including 404/405/500.
Validation errors (422) add `"fields": [{"field": "password", "message": "..."}]` and never echo
the submitted values.

**Auth and account**
| Method | Path | Notes |
|---|---|---|
| POST | `/auth/signup`, `/auth/login`, `/auth/logout` | Login rate-limited; writes `login_events` |
| GET | `/auth/me` | Current user, role; 401 when signed out (for endpoints that need a login) |
| GET | `/auth/session` | `{"user": … \| null}`, always 200: the header's "who is signed in?" on every page load, so anonymous views aren't counted as 401s |
| POST | `/auth/password` | Change password (ATO signal) |
| GET / POST | `/addresses` | List / add saved addresses (login; up to 20; a duplicate returns the existing one) |
| GET | `/countries` | Public; the 16 supported countries with their flat shipping price (ADR-0010) |
| DELETE | `/addresses/{id}` | No PATCH: addresses are immutable (ADR-0010) |

**Catalog and cart**
| Method | Path | Notes |
|---|---|---|
| GET | `/categories` | Public; the six categories (fixed in `catalog.py`) |
| GET | `/products?category=` | Public; active products, cheapest first |
| GET | `/products/{slug}` | Public; includes personalization options and supported countries |
| GET | `/cart` | Lines, subtotal, live promo and discount; shipping comes from `/cart/quote` |
| POST | `/cart/items` | `{product_id, quantity, engraving?}`: one line, up to 30 characters, no emoji (`text.clean_engraving`); refused with the reason |
| PATCH | `/cart/items/{item_id}` | Quantity; 0 removes. To change an engraving: remove the line and add it again |
| DELETE | `/cart/items/{item_id}` | |
| PUT / DELETE | `/cart/promo` | `{code}` → applies it to the cart (one answer for unknown, expired, used up; failures rate-limited per IP) / removes it |
| POST | `/uploads/voice-message` | Returns a presigned upload URL and a `voice_message_id`; max 30 s, 2 MB, audio types only |
| POST | `/cart/quote` | Requires login. `{address_id, gift_card_code?}` → cart, shipping and total, without creating an order (S3: `{shipments, gift options}`) |
| POST | `/cart/checkout` | Requires login. S2: `{address_id, expected_total_cents}`, S4: `pay_with_gift_card: {code, expected_cents}` → order in `pending_payment` (409 `total_changed`, `order_in_progress`, `cart_empty`). S3: `{shipments: [{recipient, address_id or address, is_gift, gift_message, hide_prices, delivery_date, item_ids}], gift_card_deliveries: [...]}` |
| POST | `/buy-now` | `{product_id, ...}` → one-item checkout |

**Payment, orders, gift cards**
| Method | Path | Notes |
|---|---|---|
| POST | `/orders/{id}/pay` | `{confirmation_token?}` (none when a gift card covers it all) + `Idempotency-Key` → `paid` / `in_review` / `declined` / `requires_action` |
| GET | `/orders`, `/orders/{id}` | With shipments and tracking status |
| POST | `/gift-cards/balance` | `{code}` → `{code_last4, balance_cents, held_cents}`; no login needed. **Every check counts** per device and IP (10 and 30 per hour), right code or not; wrong codes also count together with those at checkout |
| GET | `/gift-cards/sent` | Cards I bought and their status |

**Admin** (role `admin`)
| Method | Path | Notes |
|---|---|---|
| GET | `/admin/reviews` | Open reviews, by `due_at`: the store's reject at the deadline, or sooner when a florist needs flowers confirmed (delivery date less the country's lead days). Rules fired, fallback, e-gift card value, countries. Built (S6) |
| GET | `/admin/reviews/{order_id}` | Open or decided: order, items, shipments (with other accounts at the same address), card, risk reasons, the customer's other orders, decision and note. Built (S6) |
| POST | `/admin/reviews/{order_id}/decision` | `{decision: approve|reject, note, block}` → capture or cancel; `block` (reject only) lists what to blocklist; answers what the order ended as (`paid`/`canceled`) and what is blocked; a decided review is 409, a kind the order doesn't have 409 too; audited. Built (S6), page `/admin/reviews/[orderId]` |
| GET | `/admin/blocklist` | Everything blocked now, newest first: kind, hash, the order and customer, who and why, and what the hash stands for (card brand, city, browser). Built (S6), page `/admin/blocklist` |
| POST | `/admin/blocklist/{id}/removal` | `{note}` → off the blocklist, `blocklist.changed` with `blocked: false`; a removed entry is 409; audited. Built (S6) |
| GET | `/admin/orders`, `/admin/shipments` | Filters by status, decision, country, date |
| GET | `/admin/gift-cards` | Search by last 4, status. Built (S4), no page |
| POST | `/admin/gift-cards/{id}/void` | `{note}` → voids the remaining balance; audited. Built (S4), no page |
| POST | `/admin/gift-cards/{id}/resend` | `{note}` → same address, new code; the old one stops working once the new one is sent; audited. Built (S4), no page |
| GET | `/admin/users/{id}` | Logins, devices, addresses, orders, disputes |
| GET | `/admin/metrics` | Order volume, allow/review/block rates, review SLA, gift card share |

**Integrations and ops**
| Method | Path | Notes |
|---|---|---|
| POST | `/webhooks/stripe` | Signature verified; stored by event ID; processed async |
| GET | `/healthz`, `/readyz`, `/metrics` (outside `/api`, not in the schema) | Liveness, readiness (DB and schema at head; not Redis, see ADR-0005), Prometheus |

## 9. Events (`store.events`, keyed by user ID hash)
Every event: `event_id`, `event_type`, `schema_version`, `event_time`, plus a payload.
`schema_version` counts per event type (ADR-0025). `event_id` is what consumers deduplicate on.
- **User:** `user.signed_up` (success/fail) · `user.logged_in` (success/fail) ·
  `user.password_changed` · `address.added`
- **Cart:** `cart.item_added` · `cart.item_removed` · `cart.merged`
- **Order and payment:** `order.created` (items, shipments, gift flags) · `risk.decided` ·
  `payment.authorized` · `payment.captured` · `payment.declined` · `payment.canceled` ·
  `payment.refunded` · `review.decided` · `dispute.created`
- **Fulfillment:** `shipment.released` · `shipment.shipped` · `shipment.delivered` ·
  `shipment.canceled`
- **Gift cards:** `gift_card.issued` · `gift_card.balance_checked` (success/fail) ·
  `gift_card.redeemed` · `gift_card.voided`

Pydantic schemas live in `src/payguard/common/schemas.py`, shared by the store and PayGuard.
Identifiers are keyed hashes, as in the risk request (section 7); our own order, shipment, payment
and gift card IDs stay as they are.

### The blocklist (`store.blocklist`, compacted, keyed by `kind:hash`)
`blocklist.changed`: a reviewer blocked a card, device, account or address when rejecting an
order, or an admin removed an entry (ADR-0031). The store's `blocklist` table is the source of
truth; PayGuard keeps a copy in Redis for `/decide` (`payguard-blocklist-sync`). The topic is
compacted: Kafka keeps the latest message per key for good, so PayGuard rebuilds its copy by
reading the topic from the start when Redis comes back empty. Every message is the entry's whole
state (`blocked` true or false), never a change. Messages that break the contract go to
`store.blocklist.dlq`.

## 10. Frontend pages and feel
**Store:** `/` home (hero, categories, "send something far away") · `/c/[category]` ·
`/p/[slug]` product (engraving field, **voice recorder** with play-back and re-record, Add to
cart, Buy now) · `/cart` · `/checkout/[orderId]` (step 1: **"Who is this for?"** me / someone
else / split pair; step 2: address and gift options; step 3: gift card and payment) ·
`/orders/[id]` (status per shipment, tracking) · `/gift-cards` (buy, check balance) · `/account`
(addresses, orders, password, devices) · `/login` · `/signup`

**Admin:** `/admin` overview · `/admin/reviews` (built, S6) · `/admin/reviews/[orderId]` (built, S6: risk
reasons, address reuse, the customer's other orders, approve/reject with a note and what to block; a map of countries later) · `/admin/blocklist` (built, S6) · `/admin/orders` ·
`/admin/shipments` · `/admin/gift-cards` · `/admin/users/[id]` · `/admin/model`

**Feel:** warm and personal, not techy. Soft palette, rounded cards, real product photos you
generate or license, one accent color. A small "demo store, test payments only" banner on every
page. Every async action has loading, success, and error states. Declines never explain why.

## 11. Security basics (each is an interview talking point)
- Card data never reaches our servers (Payment Element + ConfirmationTokens): minimal PCI scope.
- argon2 passwords; random session IDs stored hashed; httpOnly, Secure, SameSite=Lax cookies;
  CSRF token on state-changing requests.
- Rate limits on login, signup, pay, and **gift card balance checks** (per IP, device, user).
- Gift card codes: long random codes, stored hashed, shown once; balances from an append-only
  ledger; reservations released on failure; void on dispute.
- Stripe webhook signatures verified; idempotent processing. `Idempotency-Key` on `/pay` and every
  Stripe call.
- Prices, shipping, discounts, and totals always computed on the server.
- Uploads: presigned URLs scoped to one key, size and content-type limits, length checked by the
  worker before an order can reference the file; never served from a public bucket.
- Personal data minimization: names, addresses, gift messages, and recordings stay in the store
  database; PayGuard only sees hashes and derived features. Gift messages never appear in logs.
- Admin role required for `/admin/*`; every admin action in `audit_log`.
- Simulator headers work only with `SIMULATION_MODE=true`, which can't be on in the AWS deployment.
- Pin and patch Next.js; it publishes regular security releases.

## 12. Repo layout additions
```
apps/
├── web/                  # Next.js (store + admin)
├── store_api/            # FastAPI app, models, migrations, worker
└── simulator/            # personas, scenarios, backfill and live modes
src/payguard/             # ML platform
```
uv workspace for the Python apps; pnpm for `apps/web`. Compose profile `store`: web, store-api,
store-worker, postgres, redis, mailpit (+ kafka once events are on).

## 13. Build phases (before PayGuard Phase 1)
Claude writes most of the frontend; payment, gifting, gift card, risk, and event code is where I drive.

| Phase | Build | Done when |
|---|---|---|
| **S1 — Skeleton** (2–3 wks) | Next.js + FastAPI + Postgres + Mailpit in Compose, Alembic, auth, catalog with categories, generated API types, CI for both apps, brand and layout | Sign up, log in, browse the catalog |
| **S2 — Cart and checkout** (3–4 wks) | Cart (guest + merge), addresses, ship-to-me checkout, flat shipping by country, promo codes, Payment Element + ConfirmationToken, server-side confirm, webhooks, order states, emails, Playwright | Fill a cart, pay with a test card, get a confirmation email |
| **S3 — Gifting** (3 wks) | Send as a gift, gift options, flower delivery dates, shipments and the fulfillment simulator, tracking page, engraving; *(optional)* split pairs and voice messages | Send flowers to another country for a chosen date and watch them get "delivered" |
| **S4 — Gift cards** (2 wks) | Buy, schedule, email, redeem with reservations, balance check with rate limits, ledger, void | Buy a gift card, redeem it on another account, check its balance |
| **S5 — Events** (2 wks) | Device IDs, login events, outbox, worker → Kafka, event schemas | Every action appears in Kafka as designed |
| **S6 — Risk hook + review** (2–3 wks) | `/decide` with timeout and fallback; decision service v0 (**rules only**); manual-capture holds; shipments on hold; gift cards not issued until approved; admin pages | A rule holds an order; approving it captures, ships, and issues |
| **S7 — Simulator** (3–4 wks) | Personas, scenarios, FakeProvider, sim clock, backfill (~400 days), live mode on Stripe, ground truth, delayed chargebacks | History in the lakehouse; a live run fills the review queue |
| **S8 — Care package subscription** (optional) | Stripe Billing, monthly shipments | Subscribe, renew, cancel |

**Cut line if time is short:** split pairs, voice messages, and S8. The fraud story survives
without them.

**Drills:** retry `/pay` with the same key (one charge) · send a webhook twice (processed once) ·
redeem the same gift card on two orders at once (balance never goes negative) · stop Kafka during
checkout (events arrive later) · stop PayGuard during checkout (fallback applies, metric shows it) ·
run the code guesser (rate limits stop it; events record it).

## 14. ADRs to write
- Next.js frontend-only, FastAPI as the single backend.
- Server-side sessions vs JWTs.
- Score before charge (ConfirmationToken + manual capture) vs score after.
- Fallback policy when PayGuard is down.
- Transactional outbox vs publishing to Kafka directly.
- Rules in PayGuard vs rules in the store.
- Gift card balances as a ledger vs a balance column; reservations vs spending at checkout.
- What to do with gift cards on a disputed order.
- FakeProvider for backfill vs Stripe only.
- Out of scope: tax, address verification, carriers, voice moderation, and what production would use.
