"use client";

import { Elements, PaymentElement, useElements, useStripe } from "@stripe/react-stripe-js";
import type { Appearance, Stripe } from "@stripe/stripe-js";
// The pure entry loads Stripe.js on the first loadStripe() call, not on import: only on a
// Stripe-mode checkout, never in tests or on other pages.
import { loadStripe } from "@stripe/stripe-js/pure";
import { useEffect, useId, useMemo, useRef, useState, useSyncExternalStore } from "react";

import { Button } from "@/components/ui/button";
import { Label } from "@/components/ui/label";
import { NativeSelect } from "@/components/ui/native-select";
import { api } from "@/lib/api/client";
import { errorMessage, UNREACHABLE } from "@/lib/api/errors";
import type { components } from "@/lib/api/schema";
import { formatPrice } from "@/lib/money";

type PaymentsConfig = components["schemas"]["PaymentsConfig"];
type Quote = components["schemas"]["Quote"];
/** What checkout sends for a gift (store-api checkout_api.Gift); null when it's for me. */
export type Gift = components["schemas"]["Gift"];
/** Who the order's e-gift cards go to (checkout_api.GiftCardDelivery); null without any. */
export type GiftCards = components["schemas"]["GiftCardDelivery"];
/** The gift card that pays, and what the quote said it covers (checkout_api.PayWithGiftCard). */
type PayWithGiftCard = components["schemas"]["PayWithGiftCard"];

/** An order that left checkout: paid, held while the store confirms it (review), or waiting for
 * the bank (3D Secure). `giftFor`: the recipient's name, when it was sent as a gift. */
export type Placed = {
  orderId: string;
  status: "paid" | "in_review" | "requires_action";
  /** Who pays what: the payment card, and the customer's gift card. */
  cardCents: number;
  giftCardCents: number;
  giftFor?: string;
  /** Where its e-gift cards go, as a sentence. */
  giftCards?: string;
};

/** The order a "Place order" created; kept in case its answer was lost but it got paid. */
type Attempt = Omit<Placed, "status">;

type Outcome =
  | { kind: "placed"; placed: Placed }
  | { kind: "action"; attempt: Attempt; clientSecret: string }
  | { kind: "failed"; message: string; totalChanged?: boolean };

// The fake provider's tokens (store-api payments.FAKE_TOKENS): local dev and tests, no Stripe.
// Sent as `<token>.<suffix>`: a card that behaves like the token, with a fingerprint of its own.
const FAKE_CARDS = [
  { token: "fake_visa", label: "Visa - pays" },
  { token: "fake_declined", label: "Mastercard - declined" },
  { token: "fake_insufficient_funds", label: "Visa - insufficient funds" },
  { token: "fake_3ds", label: "Visa - asks for 3D Secure" },
  { token: "fake_lost_answer", label: "Visa - pays, but the answer is lost" },
] as const;

// One Stripe.js instance per key, created outside render (Stripe's advice): recreating it on
// every render would reload the iframe and lose what the customer typed.
const stripes = new Map<string, Promise<Stripe | null>>();
function stripeFor(key: string) {
  let stripe = stripes.get(key);
  if (!stripe) {
    stripe = loadStripe(key);
    stripes.set(key, stripe);
  }
  return stripe;
}

/** The fields the customer types on this page; the server's reason follows the label, or stands
 * alone. An email address has one way to be wrong here. */
const FIELD_ERRORS: Record<string, (reason: string) => string> = {
  "gift.message": (reason) => `Gift message: ${reason}`,
  "gift_cards.message": (reason) => `Gift card message: ${reason}`,
  "gift_cards.sender_name": (reason) => reason,
  "gift_cards.recipient_email": () => "Enter the email address the gift card should go to.",
};

/** "We'll email the gift card to sam@example.com on February 14." */
function giftCardsSentence(details: GiftCards, quote: Quote): string {
  const count = quote.cart.lines
    .filter((line) => line.available && line.product.fulfillment === "digital")
    .reduce((n, line) => n + line.quantity, 0);
  const when = details.send_on
    ? `on ${new Date(`${details.send_on}T00:00:00`).toLocaleDateString("en-US", {
        month: "long",
        day: "numeric",
        year: "numeric",
      })}`
    : "right away";
  return `We'll email the gift ${count === 1 ? "card" : "cards"} to ${details.recipient_email} ${when}.`;
}

/** Checkout, then pay. The card was already turned into a token by Stripe.js (or is a fake
 * token), so the store never sees it. Checkout sends the total the customer was shown; the
 * server refuses if it moved. Pay may answer paid, declined, or "ask the bank" (3D Secure).
 *
 * Every attempt is a new checkout, which replaces the previous attempt's order. If that one
 * was paid after all (its answer was lost), checkout says `order_paid` instead of charging
 * again (ADR-0017), and the customer gets that order's thank-you page. */
async function placeOrder(
  addressId: string | null,
  quote: Quote,
  /** Null when a gift card covers everything: there is no card to charge. */
  token: string | null,
  details: Pick<StepProps, "gift" | "deliveryDate" | "giftCards" | "payWithGiftCard">,
  attempt: { current: Attempt | null },
): Promise<Outcome> {
  try {
    const checkout = await api.POST("/api/cart/checkout", {
      body: {
        address_id: addressId,
        expected_total_cents: quote.total_cents,
        gift: details.gift,
        delivery_date: details.deliveryDate,
        gift_cards: details.giftCards,
        pay_with_gift_card: details.payWithGiftCard,
      },
    });
    if (!checkout.data) {
      const detail = (checkout.error as { error?: CheckoutError } | undefined)?.error;
      if (detail?.code === "order_paid" && attempt.current) {
        return { kind: "placed", placed: { ...attempt.current, status: "paid" } };
      }
      for (const { field, message } of detail?.fields ?? []) {
        const explain = FIELD_ERRORS[field];
        if (explain) return { kind: "failed", message: explain(message) };
      }
      if (detail?.code?.startsWith("gift_card_")) {
        // Used up since the quote. The new quote drops it and says why, next to the code.
        const message = "Your gift card can't be used anymore. Check your total and try again.";
        return { kind: "failed", message, totalChanged: true };
      }
      const totalChanged = detail?.code === "total_changed";
      return { kind: "failed", message: errorMessage(checkout.error), totalChanged };
    }
    const order = checkout.data;
    attempt.current = {
      orderId: order.id,
      cardCents: order.card_amount_cents,
      giftCardCents: order.gift_card_cents,
      giftFor: order.gift ? order.ship_to?.name : undefined,
      giftCards: order.gift_cards ? giftCardsSentence(order.gift_cards, quote) : undefined,
    };
    const { data, error } = await api.POST("/api/orders/{order_id}/pay", {
      params: { path: { order_id: order.id } },
      body: { confirmation_token: token },
    });
    if (!data) return { kind: "failed", message: errorMessage(error) };
    switch (data.status) {
      case "paid":
      case "in_review":
        return { kind: "placed", placed: { ...attempt.current, status: data.status } };
      case "requires_action":
        return { kind: "action", attempt: attempt.current, clientSecret: data.client_secret ?? "" };
      case "declined":
        return { kind: "failed", message: data.message };
    }
  } catch {
    return { kind: "failed", message: UNREACHABLE };
  }
}

type CheckoutError = { code?: string; fields?: { field: string; message: string }[] };

type StepProps = {
  /** Null until one is chosen, or when nothing ships. */
  addressId: string | null;
  /** Something ships and no address is chosen yet. */
  needsAddress: boolean;
  quote: Quote | undefined;
  gift: Gift | null;
  /** The flowers' day (YYYY-MM-DD), when the cart has flowers. */
  deliveryDate: string | null;
  giftCards: GiftCards | null;
  payWithGiftCard: PayWithGiftCard | null;
  /** Something above has to be fixed first; the page says what. */
  blocked: boolean;
  onPlaced: (placed: Placed) => void;
  /** The server's total moved since the quote: show the new one before trying again. The
   * message is kept by the page, since the form unmounts while the new quote loads. */
  onTotalChanged: (message: string) => void;
  /** That message, until the next attempt (`onAttempt`). */
  notice: string | null;
  onAttempt: () => void;
};

/** Checkout, step two: the card, and "Place order". */
export function PaymentStep(props: StepProps) {
  const [config, setConfig] = useState<PaymentsConfig | "error" | null>(null);

  useEffect(() => {
    const controller = new AbortController();
    api
      .GET("/api/payments/config", { signal: controller.signal })
      .then(({ data }) => !controller.signal.aborted && setConfig(data ?? "error"))
      .catch(() => !controller.signal.aborted && setConfig("error"));
    return () => controller.abort();
  }, []);

  return (
    <section className="flex min-w-0 flex-col gap-5" aria-labelledby="payment">
      <h2 id="payment" className="text-xl font-semibold">
        Payment
      </h2>
      {props.notice && (
        <p role="alert" className="rounded-lg border border-destructive/40 p-3 text-sm text-destructive">
          {props.notice}
        </p>
      )}
      {config === null && <div className="h-40 animate-pulse rounded-lg bg-muted" aria-hidden />}
      {config === "error" && (
        <p role="alert" className="text-muted-foreground">
          {"We couldn't load the payment form. Please try again in a moment."}
        </p>
      )}
      {config !== null && config !== "error" && props.needsAddress && (
        <p className="text-muted-foreground">Choose an address to see your total.</p>
      )}
      {config !== null && config !== "error" && props.quote && (
        props.quote.card_amount_cents === 0 ? (
          <NoCardForm {...props} quote={props.quote} />
        ) : config.provider === "stripe" && config.publishable_key ? (
          <StripeElements publishableKey={config.publishable_key} amount={props.quote.card_amount_cents}>
            <StripeCardForm {...props} quote={props.quote} />
          </StripeElements>
        ) : (
          <FakeCardForm {...props} quote={props.quote} />
        )
      )}
    </section>
  );
}

const DARK = "(prefers-color-scheme: dark)";
function subscribeToScheme(onChange: () => void) {
  const query = window.matchMedia(DARK);
  query.addEventListener("change", onChange);
  return () => query.removeEventListener("change", onChange);
}

/** Stripe's card fields live in its iframe, so they can't see our CSS. Hand them the site's
 * colors (globals.css tokens, which follow the light or dark scheme) and its font. */
function appearanceFor(dark: boolean): Appearance {
  const token = (name: string) =>
    getComputedStyle(document.documentElement).getPropertyValue(name).trim();
  return {
    theme: dark ? "night" : "stripe",
    variables: {
      colorPrimary: token("--primary"),
      colorBackground: token("--background"),
      colorText: token("--foreground"),
      colorTextSecondary: token("--muted-foreground"),
      colorDanger: token("--destructive"),
      fontFamily: "Inter, system-ui, sans-serif",
      fontSizeBase: "14px",
      borderRadius: "10px",
    },
    rules: {
      ".Input": { border: `1px solid ${token("--input")}`, boxShadow: "none" },
      ".Input:focus": { borderColor: token("--ring"), boxShadow: `0 0 0 3px ${token("--ring")}55` },
      ".Label": { fontWeight: "500", color: token("--foreground") },
    },
  };
}

function StripeElements({
  publishableKey,
  amount,
  children,
}: {
  publishableKey: string;
  amount: number;
  children: React.ReactNode;
}) {
  const dark = useSyncExternalStore(
    subscribeToScheme,
    () => window.matchMedia(DARK).matches,
    () => false,
  );
  const appearance = useMemo(() => appearanceFor(dark), [dark]);
  return (
    <Elements
      stripe={stripeFor(publishableKey)}
      options={{
        mode: "payment",
        amount,
        currency: "usd",
        // Cards only, no redirects: matches the PaymentIntent the store creates.
        allowedPaymentMethodTypes: ["card"],
        appearance,
        fonts: [{ cssSrc: "https://fonts.googleapis.com/css2?family=Inter:wght@400;500&display=swap" }],
      }}
    >
      {children}
    </Elements>
  );
}

type FormProps = StepProps & { quote: Quote };

/** Reports an attempt that ended without the bank: the message to show, or null when the order
 * left checkout (the page moves on). */
function settle(outcome: Exclude<Outcome, { kind: "action" }>, props: FormProps): string | null {
  if (outcome.kind === "placed") {
    props.onPlaced(outcome.placed);
    return null;
  }
  if (outcome.totalChanged) {
    props.onTotalChanged(outcome.message);
    return null; // shown by the page, above the new quote
  }
  return outcome.message;
}

function waitingForBank(attempt: Attempt): Placed {
  return { ...attempt, status: "requires_action" };
}

function StripeCardForm(props: FormProps) {
  const stripe = useStripe();
  const elements = useElements();
  const attempt = useRef<Attempt | null>(null);
  const [pending, setPending] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [loaded, setLoaded] = useState<"loading" | "ready" | "failed">("loading");

  async function onSubmit(event: React.FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (!stripe || !elements) return; // Stripe.js still loading; the button is disabled then
    setPending(true);
    setError(null);
    props.onAttempt();
    // Validates the card fields in Stripe's iframe, then turns them into a token for our server.
    const submitted = await elements.submit();
    const created = submitted.error
      ? submitted
      : await stripe.createConfirmationToken({ elements });
    if (created.error || !("confirmationToken" in created) || !created.confirmationToken) {
      // A field problem is already shown under the field, inside Stripe's form: don't repeat it.
      const inline = created.error?.type === "validation_error";
      setError(inline ? null : (created.error?.message ?? "Check your card details and try again."));
      setPending(false);
      return;
    }
    const outcome = await placeOrder(
      props.addressId,
      props.quote,
      created.confirmationToken.id,
      props,
      attempt,
    );
    if (outcome.kind === "action") {
      // 3D Secure: Stripe shows the bank's check in a modal. The order stays requires_action
      // until Stripe's webhook tells the store how it ended.
      const { error: actionError } = await stripe.handleNextAction({
        clientSecret: outcome.clientSecret,
      });
      if (actionError) {
        setError(actionError.message ?? "Your bank couldn't confirm the payment.");
        setPending(false);
        return;
      }
      props.onPlaced(waitingForBank(outcome.attempt));
      return;
    }
    const message = settle(outcome, props);
    if (message) {
      setError(message);
      setPending(false);
    }
  }

  return (
    <PayForm
      onSubmit={onSubmit}
      pending={pending}
      ready={!!stripe && loaded === "ready" && !props.blocked}
      error={
        error ??
        (loaded === "failed" ? "We couldn't load the card form. Please try again in a moment." : null)
      }
      quote={props.quote}
    >
      {loaded === "loading" && <div className="h-36 animate-pulse rounded-lg bg-muted" aria-hidden />}
      <PaymentElement
        options={{
          layout: "tabs",
          // No Link: it pays from a saved wallet (card, bank, Klarna), so the card details the
          // store records (brand, country, fingerprint) would no longer be the card typed here.
          wallets: { link: "never" },
          // Billing country starts as the shipping country, not Stripe's guess from the IP.
          defaultValues: { billingDetails: { address: { country: props.quote.ship_to?.country } } },
        }}
        onReady={() => setLoaded("ready")}
        onLoadError={() => setLoaded("failed")}
      />
    </PayForm>
  );
}

/** A gift card covers the whole order: nothing to fill in, only the button. */
function NoCardForm(props: FormProps) {
  const attempt = useRef<Attempt | null>(null);
  const [pending, setPending] = useState(false);
  const [error, setError] = useState<string | null>(null);

  async function onSubmit(event: React.FormEvent<HTMLFormElement>) {
    event.preventDefault();
    setPending(true);
    setError(null);
    props.onAttempt();
    const outcome = await placeOrder(props.addressId, props.quote, null, props, attempt);
    if (outcome.kind === "action") return; // only a card can ask the bank
    const message = settle(outcome, props);
    if (message) {
      setError(message);
      setPending(false);
    }
  }

  return (
    <PayForm
      onSubmit={onSubmit}
      pending={pending}
      ready={!props.blocked}
      error={error}
      quote={props.quote}
    >
      <p className="text-muted-foreground">
        Your gift card covers this order, so you don&apos;t need a card.
      </p>
    </PayForm>
  );
}

function FakeCardForm(props: FormProps) {
  const id = useId();
  // This customer's own card: the same one on every attempt from this page, a different one for
  // the next customer. Without it every fake-mode customer shares one card, and PayGuard
  // rightly reviews that card as used by many accounts.
  const [cardSuffix] = useState(() => crypto.randomUUID().slice(0, 8));
  const attempt = useRef<Attempt | null>(null);
  const [pending, setPending] = useState(false);
  const [error, setError] = useState<string | null>(null);

  async function onSubmit(event: React.FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const token = `${String(new FormData(event.currentTarget).get("card"))}.${cardSuffix}`;
    setPending(true);
    setError(null);
    props.onAttempt();
    const outcome = await placeOrder(
      props.addressId,
      props.quote,
      token,
      props,
      attempt,
    );
    if (outcome.kind === "action") {
      // No bank to ask in fake mode: the order waits in requires_action like a real 3DS one.
      props.onPlaced(waitingForBank(outcome.attempt));
      return;
    }
    const message = settle(outcome, props);
    if (message) {
      setError(message);
      setPending(false);
    }
  }

  return (
    <PayForm
      onSubmit={onSubmit}
      pending={pending}
      ready={!props.blocked}
      error={error}
      quote={props.quote}
    >
      <div className="flex flex-col gap-2">
        <Label htmlFor={id}>Test card</Label>
        <NativeSelect id={id} name="card" defaultValue="fake_visa">
          {FAKE_CARDS.map((card) => (
            <option key={card.token} value={card.token}>
              {card.label}
            </option>
          ))}
        </NativeSelect>
        <p className="text-sm text-muted-foreground">
          Test mode: the store is using its fake payment provider. No card is charged.
        </p>
      </div>
    </PayForm>
  );
}

function PayForm({
  onSubmit,
  pending,
  ready,
  error,
  quote,
  children,
}: {
  onSubmit: (event: React.FormEvent<HTMLFormElement>) => void;
  pending: boolean;
  ready: boolean;
  error: string | null;
  quote: Quote;
  children: React.ReactNode;
}) {
  const errorId = useId();
  const toPay = quote.card_amount_cents;
  const label = toPay ? `Place order · ${formatPrice(toPay)}` : "Place order";
  return (
    <form
      className="flex flex-col gap-5"
      onSubmit={onSubmit}
      aria-label="Payment"
      aria-describedby={error ? errorId : undefined}
    >
      {children}
      {error && (
        <p id={errorId} role="alert" className="text-sm text-destructive">
          {error}
        </p>
      )}
      <Button type="submit" size="lg" className="self-start" disabled={!ready || pending}>
        {pending ? "Placing order…" : label}
      </Button>
    </form>
  );
}
