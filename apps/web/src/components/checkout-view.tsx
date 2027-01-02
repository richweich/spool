"use client";

import Link from "next/link";
import { useCallback, useEffect, useId, useState } from "react";

import { type Cart, useCart } from "@/components/cart-provider";
import { useSession } from "@/components/session-provider";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { NativeSelect } from "@/components/ui/native-select";
import { Textarea } from "@/components/ui/textarea";
import { PaymentStep, type Placed } from "@/components/payment-step";
import { api } from "@/lib/api/client";
import { errorMessage, UNREACHABLE } from "@/lib/api/errors";
import type { components } from "@/lib/api/schema";
import { GIFT_CODE_MAX } from "@/lib/gift-code";
import { formatPrice } from "@/lib/money";
import { withNext } from "@/lib/next-path";

export type Address = components["schemas"]["AddressOut"];
type Country = components["schemas"]["CountryOut"];
type Quote = components["schemas"]["Quote"];

type Loaded<T> = { status: "loading" } | { status: "ready"; data: T } | { status: "error" };

async function load<T>(
  call: () => Promise<{ data?: T }>,
): Promise<Loaded<T>> {
  try {
    const { data } = await call();
    return data ? { status: "ready", data } : { status: "error" };
  } catch {
    return { status: "error" };
  }
}

/** Checkout: where it goes, what it costs, and the card. Then a confirmation. */
export function CheckoutView() {
  const { session } = useSession();
  const { state, reload } = useCart();
  const [placed, setPlaced] = useState<Placed | null>(null);
  // Here, not in the form: after a payment the bank refused, "Back to checkout" still has it.
  const [giftCode, setGiftCode] = useState<string | null>(null);
  const reloadCart = useCallback(() => void reload(), [reload]);

  // First: a paid order closes the cart, and the empty cart below must not replace the thanks.
  if (placed) {
    return (
      <OrderPlaced
        placed={placed}
        onPaid={reloadCart} // paid or held after 3D Secure: the cart closed, the badge empties
        onRetry={() => setPlaced(null)} // declined by the bank: the cart is still open
      />
    );
  }
  if (session.status === "loading" || state.status === "loading") return <CheckoutSkeleton />;
  if (state.status === "error") return <Failed what="your cart" />;
  // Before the login prompt: "log in, your cart comes with you" means nothing for an empty cart.
  if (state.cart.item_count === 0) {
    return (
      <div className="flex flex-col items-start gap-4">
        <p className="text-muted-foreground">Your cart is empty.</p>
        <Button asChild>
          <Link href="/">Browse gifts</Link>
        </Button>
      </div>
    );
  }
  if (session.status === "signed-out") return <LogInFirst />;
  return (
    <Checkout
      cart={state.cart}
      giftCode={giftCode}
      onGiftCode={setGiftCode}
      onPlaced={(order) => {
        setPlaced(order);
        void reload(); // the header badge: a paid order's cart is closed, a new one is empty
      }}
      onTotalChanged={() => void reload()} // a new cart object quotes again
    />
  );
}

// After 3D Secure the order waits for Stripe's webhook (worker.py). Ask the store every couple of
// seconds, for a minute at most: the bank's answer usually lands within seconds.
export const POLL_EVERY_MS = 2000;
export const POLL_FOR_MS = 60_000;

type Shown = Placed["status"] | "declined" | "slow";

/** The order's status as the customer should see it, checked again while the bank decides. */
function useSettledStatus(placed: Placed, onPaid: () => void): Shown {
  const [shown, setShown] = useState<Shown>(placed.status);

  useEffect(() => {
    if (placed.status !== "requires_action") return;
    const controller = new AbortController();
    const started = Date.now();
    let timer: ReturnType<typeof setTimeout> | undefined;
    const check = async () => {
      try {
        const { data } = await api.GET("/api/orders/{order_id}", {
          params: { path: { order_id: placed.orderId } },
          signal: controller.signal,
        });
        if (controller.signal.aborted) return;
        if (data?.status === "paid" || data?.status === "in_review") {
          setShown(data.status);
          onPaid();
          return;
        }
        // Canceled: another tab checked out again, or the bank's check was left open for so long
        // that the store ended the order. For the customer it's the same: nothing was charged.
        if (data?.status === "declined" || data?.status === "canceled") {
          setShown("declined");
          return;
        }
      } catch {
        if (controller.signal.aborted) return; // left the page
        // A failed check (network blip) just waits for the next one.
      }
      if (Date.now() - started >= POLL_FOR_MS) {
        setShown("slow");
        return;
      }
      timer = setTimeout(() => void check(), POLL_EVERY_MS);
    };
    timer = setTimeout(() => void check(), POLL_EVERY_MS);
    return () => {
      controller.abort();
      clearTimeout(timer);
    };
  }, [placed, onPaid]);

  return shown;
}

/** Who paid what, as a sentence. */
function charged({ cardCents, giftCardCents }: Placed): string {
  if (giftCardCents === 0) return `We charged ${formatPrice(cardCents)} to your card.`;
  if (cardCents === 0) return `Your gift card paid for all of it: ${formatPrice(giftCardCents)}.`;
  return `Your gift card paid ${formatPrice(giftCardCents)}, and we charged ${formatPrice(cardCents)} to your card.`;
}

const PLACED_COPY: Record<Shown, { title: string; body: (placed: Placed) => string }> = {
  paid: {
    title: "Thank you, your order is placed.",
    body: charged,
  },
  // Held for review: nothing is taken yet, and the customer isn't told why.
  in_review: {
    title: "Thanks, we're confirming your order.",
    body: ({ cardCents }) =>
      cardCents
        ? `We've placed a hold of ${formatPrice(cardCents)} on your card and will charge it once your order is confirmed. We'll email you then.`
        : "We'll email you as soon as it's confirmed.",
  },
  requires_action: {
    title: "We're confirming your payment.",
    body: () => "Your bank is checking the payment. This page updates as soon as it answers.",
  },
  slow: {
    title: "We're confirming your payment.",
    body: () =>
      "Your bank is taking longer than usual. Your order goes ahead as soon as it confirms.",
  },
  declined: {
    title: "Your bank didn't confirm the payment.",
    body: ({ giftCardCents }) =>
      `Nothing was charged${giftCardCents ? ", your gift card has its money back," : ","} and your cart is still here. Try again or use another card.`,
  },
};

function OrderPlaced({
  placed,
  onPaid,
  onRetry,
}: {
  placed: Placed;
  onPaid: () => void;
  onRetry: () => void;
}) {
  const shown = useSettledStatus(placed, onPaid);
  const copy = PLACED_COPY[shown];
  return (
    <div className="flex max-w-lg flex-col items-start gap-4" role="status">
      <h2 className="text-2xl font-semibold">{copy.title}</h2>
      <p className="text-muted-foreground">{copy.body(placed)}</p>
      {placed.giftCards && shown !== "declined" && (
        <p className="break-words text-muted-foreground">{placed.giftCards}</p>
      )}
      {placed.giftFor && shown !== "declined" && (
        <p className="text-muted-foreground">{`We'll send it to ${placed.giftFor} as a gift.`}</p>
      )}
      <p className="text-sm text-muted-foreground">
        Order <span className="font-mono">{placed.orderId.slice(0, 8)}</span>
      </p>
      {shown === "declined" ? (
        <Button onClick={onRetry}>Back to checkout</Button>
      ) : (
        <Button asChild>
          <Link href="/">Keep browsing</Link>
        </Button>
      )}
    </div>
  );
}

function LogInFirst() {
  return (
    <div className="flex max-w-md flex-col items-start gap-4">
      <p className="text-muted-foreground">
        Log in to check out. Your cart comes with you.
      </p>
      <div className="flex flex-wrap gap-3">
        <Button asChild>
          <Link href={withNext("/login", "/checkout")}>Log in</Link>
        </Button>
        <Button asChild variant="outline">
          <Link href={withNext("/signup", "/checkout")}>Create an account</Link>
        </Button>
      </div>
    </div>
  );
}

function Failed({ what }: { what: string }) {
  return (
    <p role="alert" className="text-muted-foreground">
      {`We couldn't load ${what}. Please try again in a moment.`}
    </p>
  );
}

type QuoteState = {
  addressId: string | null;
  basis: Cart;
  /** The gift card code it was made with. */
  giftCode: string | null;
  quote?: Quote;
  error?: string;
};

/** "Who is this for?": null for me, or the gift's card and packing slip. */
type GiftChoice = { message: string; hidePrices: boolean } | null;

/** Who the e-gift cards go to. `day` is null until one is picked: right after payment. */
type GiftCardChoice = { email: string; from: string; message: string; day: string | null };

/** Mirrors store-api's SENDER_NAME_MAX. */
const SENDER_NAME_MAX = 60;

/** Mirrors store-api's GIFT_MESSAGE_MAX; the server checks again (and counts lines). */
export const GIFT_MESSAGE_MAX = 250;

function Checkout({
  cart,
  giftCode,
  onGiftCode,
  onPlaced,
  onTotalChanged,
}: {
  cart: Cart;
  /** A gift card to pay with: applied, or being checked by the next quote. */
  giftCode: string | null;
  onGiftCode: (code: string | null) => void;
  onPlaced: (placed: Placed) => void;
  onTotalChanged: () => void;
}) {
  const [notice, setNotice] = useState<string | null>(null);
  const [addresses, setAddresses] = useState<Loaded<Address[]>>({ status: "loading" });
  const [countries, setCountries] = useState<Loaded<Country[]>>({ status: "loading" });
  const [selectedId, setSelectedId] = useState<string | null>(null);
  const [adding, setAdding] = useState(false);
  const [quoted, setQuoted] = useState<QuoteState | null>(null);
  const [giftCodeError, setGiftCodeError] = useState<string | null>(null);
  const [gift, setGift] = useState<GiftChoice>(null);
  const [pickedDay, setPickedDay] = useState<string | null>(null);
  const [giftCard, setGiftCard] = useState<GiftCardChoice>({
    email: "",
    from: "",
    message: "",
    day: null,
  });
  const sold = cart.lines.filter((line) => line.available);
  const ships = sold.some((line) => line.product.fulfillment !== "digital");
  const hasGiftCards = sold.some((line) => line.product.fulfillment === "digital");

  useEffect(() => {
    const controller = new AbortController();
    const signal = controller.signal;
    void load(() => api.GET("/api/addresses", { signal })).then((next) => {
      if (!signal.aborted) setAddresses(next);
    });
    void load(() => api.GET("/api/countries", { signal })).then((next) => {
      if (!signal.aborted) setCountries(next);
    });
    return () => controller.abort();
  }, []);

  const saved = addresses.status === "ready" ? addresses.data : [];
  // The newest address until the customer picks one: usually the one they just used.
  const chosenId = saved.some((a) => a.id === selectedId) ? selectedId : (saved[0]?.id ?? null);
  const addressId = ships ? chosenId : null; // e-gift cards alone go nowhere by post
  const quotable = !ships || !!addressId;

  // Quote again whenever the address, the cart or the gift card changes. The numbers come from the
  // server, the same way checkout will compute them, so the page never adds up prices itself.
  useEffect(() => {
    if (!quotable) return;
    const controller = new AbortController();
    const settle = (result: Pick<QuoteState, "quote" | "error">) => {
      if (controller.signal.aborted) return;
      if (result.error && giftCode) {
        // Drop the code and say why; the quote without it follows. So a bad code, or a card
        // emptied elsewhere, never stands between the customer and a total they can pay.
        setGiftCodeError(result.error);
        onGiftCode(null);
        return;
      }
      setQuoted({ addressId, basis: cart, giftCode, ...result });
    };
    api
      .POST("/api/cart/quote", {
        body: { address_id: addressId, gift_card_code: giftCode },
        signal: controller.signal,
      })
      .then(({ data, error }) => settle(data ? { quote: data } : { error: errorMessage(error) }))
      .catch(() => settle({ error: UNREACHABLE }));
    return () => controller.abort();
  }, [quotable, addressId, cart, giftCode, onGiftCode]);

  // While a gift card is checked, the quote without it stays: replacing it would unmount the
  // payment form, and with it the card number the customer typed. Paying waits, though.
  const current =
    quoted && quoted.addressId === addressId && quoted.basis === cart ? quoted : null;
  const checkingCode = !!current && current.giftCode !== giftCode;
  // Flowers: the customer's day while it fits this address's window, else the earliest one.
  const flowerWindow = current?.quote?.flower_window ?? null;
  const deliveryDay = flowerWindow
    ? pickedDay && pickedDay >= flowerWindow.earliest && pickedDay <= flowerWindow.latest
      ? pickedDay
      : flowerWindow.earliest
    : null;
  const floristClosed =
    !!deliveryDay && !flowerWindow?.delivers_on_sundays && isSunday(deliveryDay);

  function onSaved(address: Address) {
    setAddresses({ status: "ready", data: [address, ...saved.filter((a) => a.id !== address.id)] });
    setSelectedId(address.id);
    setAdding(false);
  }

  const countryName = (code: string) =>
    (countries.status === "ready" && countries.data.find((c) => c.code === code)?.name) || code;
  // "the Philippines": the name as it reads after "in".
  const countryInSentence = (code: string) =>
    (countries.status === "ready" && countries.data.find((c) => c.code === code)?.in_sentence) ||
    code;

  return (
    // Phones: address, summary, payment, so the total shows before the button. Wide screens:
    // address and payment on the left, the summary beside them.
    <div className="grid gap-10 lg:grid-cols-[minmax(0,1fr)_22rem] lg:items-start">
      <div className="flex min-w-0 flex-col gap-10">
        {ships && <WhoFor gift={gift} onChange={setGift} />}
        {ships && (
          <section className="flex min-w-0 flex-col gap-5" aria-labelledby="ship-to">
            <h2 id="ship-to" className="text-xl font-semibold">
              {gift ? "Their address" : "Ship to"}
            </h2>
            {addresses.status === "loading" && <AddressesSkeleton />}
            {addresses.status === "error" && <Failed what="your addresses" />}
            {addresses.status === "ready" && saved.length > 0 && (
              <fieldset className="flex flex-col gap-3">
                <legend className="sr-only">Saved addresses</legend>
                {saved.map((address) => (
                  <label
                    key={address.id}
                    className="flex cursor-pointer gap-3 rounded-lg border p-4 transition-colors hover:bg-muted/50 has-[:checked]:border-primary has-[:checked]:bg-muted/40 has-[:focus-visible]:ring-[3px] has-[:focus-visible]:ring-ring/50"
                  >
                    <input
                      type="radio"
                      name="address"
                      value={address.id}
                      checked={address.id === addressId}
                      onChange={() => setSelectedId(address.id)}
                      className="mt-1 size-4 shrink-0 accent-primary"
                    />
                    <AddressLines address={address} country={countryName(address.country)} />
                  </label>
                ))}
              </fieldset>
            )}
            {addresses.status === "ready" &&
              (adding || saved.length === 0 ? (
                <AddressForm
                  countries={countries.status === "ready" ? countries.data : []}
                  forGift={!!gift}
                  onSaved={onSaved}
                  onCancel={saved.length > 0 ? () => setAdding(false) : undefined}
                />
              ) : (
                <Button variant="outline" className="self-start" onClick={() => setAdding(true)}>
                  Add a new address
                </Button>
              ))}
          </section>
        )}
        {flowerWindow && deliveryDay && current?.quote?.ship_to && (
          <FlowerDay
            window={flowerWindow}
            day={deliveryDay}
            closed={floristClosed}
            country={countryInSentence(current.quote.ship_to.country)}
            onChange={setPickedDay}
          />
        )}
        {ships && gift && <GiftCard gift={gift} onChange={setGift} />}
        {hasGiftCards && (
          <GiftCardDetails
            choice={giftCard}
            window={current?.quote?.gift_card_window ?? null}
            onChange={setGiftCard}
          />
        )}
      </div>
      <div className="lg:col-start-2 lg:row-span-2 lg:row-start-1">
        <OrderSummary
          cart={cart}
          ships={ships}
          quoted={quotable ? current : null}
          waiting={quotable && !current}
        >
          <PayWithGiftCard
            applied={current?.quote?.gift_card ?? null}
            toPayCents={current?.quote?.card_amount_cents ?? 0}
            usable={ships}
            mixed={hasGiftCards}
            pending={checkingCode || (!!giftCode && !current)}
            disabled={!quotable}
            error={giftCodeError}
            onApply={(code) => {
              setGiftCodeError(null);
              onGiftCode(code);
            }}
            onRemove={() => onGiftCode(null)}
          />
        </OrderSummary>
      </div>
      <PaymentStep
        addressId={addressId}
        needsAddress={!quotable}
        quote={current?.quote}
        payWithGiftCard={
          current?.giftCode && current.quote?.gift_card
            ? { code: current.giftCode, expected_cents: current.quote.gift_card.amount_cents }
            : null
        }
        gift={ships && gift ? { message: gift.message || null, hide_prices: gift.hidePrices } : null}
        giftCards={
          hasGiftCards
            ? {
                recipient_email: giftCard.email,
                sender_name: giftCard.from,
                message: giftCard.message || null,
                send_on: giftCard.day,
              }
            : null
        }
        deliveryDate={deliveryDay}
        // A closed florist: the reason is shown next to the date.
        blocked={floristClosed || checkingCode}
        onPlaced={onPlaced}
        onTotalChanged={(message) => {
          setNotice(message);
          onTotalChanged();
        }}
        notice={notice}
        onAttempt={() => setNotice(null)}
      />
    </div>
  );
}

const CHOICE =
  "flex cursor-pointer gap-3 rounded-lg border p-4 transition-colors hover:bg-muted/50 has-[:checked]:border-primary has-[:checked]:bg-muted/40 has-[:focus-visible]:ring-[3px] has-[:focus-visible]:ring-ring/50";

/** Checkout, step one: for me, or a gift for someone else. */
function WhoFor({ gift, onChange }: { gift: GiftChoice; onChange: (gift: GiftChoice) => void }) {
  const options = [
    { value: "me", title: "For me", detail: "Ship it to my address." },
    {
      value: "gift",
      title: "A gift for someone else",
      detail: "Add a message for the card, and leave prices off the packing slip.",
    },
  ] as const;
  return (
    <fieldset className="flex min-w-0 flex-col gap-5">
      <legend className="mb-5 text-xl font-semibold">Who is this for?</legend>
      <div className="grid gap-3 sm:grid-cols-2">
        {options.map((option) => (
          <label key={option.value} className={CHOICE}>
            <input
              type="radio"
              name="who-for"
              value={option.value}
              checked={(option.value === "gift") === !!gift}
              onChange={() =>
                onChange(option.value === "gift" ? (gift ?? { message: "", hidePrices: true }) : null)
              }
              className="mt-1 size-4 shrink-0 accent-primary"
            />
            <span className="flex min-w-0 flex-col text-sm">
              <span className="font-medium">{option.title}</span>
              <span className="text-muted-foreground">{option.detail}</span>
            </span>
          </label>
        ))}
      </div>
    </fieldset>
  );
}

/** E-gift cards: who they are emailed to, from whom, and when. */
function GiftCardDetails({
  choice,
  window,
  onChange,
}: {
  choice: GiftCardChoice;
  window: Quote["gift_card_window"];
  onChange: (choice: GiftCardChoice) => void;
}) {
  const id = useId();
  return (
    <section className="flex min-w-0 flex-col gap-5" aria-labelledby={`${id}-heading`}>
      <h2 id={`${id}-heading`} className="text-xl font-semibold">
        E-gift card
      </h2>
      <div className="grid gap-4 sm:grid-cols-2">
        <div className="flex flex-col gap-2">
          <Label htmlFor={`${id}-to`}>Recipient&apos;s email</Label>
          <Input
            id={`${id}-to`}
            type="email"
            autoComplete="off"
            value={choice.email}
            onChange={(event) => onChange({ ...choice, email: event.target.value })}
          />
        </div>
        <div className="flex flex-col gap-2">
          <Label htmlFor={`${id}-from`}>Your name</Label>
          <Input
            id={`${id}-from`}
            autoComplete="name"
            maxLength={SENDER_NAME_MAX}
            value={choice.from}
            onChange={(event) => onChange({ ...choice, from: event.target.value })}
          />
        </div>
      </div>
      <div className="flex flex-col gap-2">
        <Label htmlFor={`${id}-message`}>Message in the email (optional)</Label>
        <Textarea
          id={`${id}-message`}
          value={choice.message}
          maxLength={GIFT_MESSAGE_MAX}
          rows={4}
          aria-describedby={`${id}-count`}
          onChange={(event) => onChange({ ...choice, message: event.target.value })}
        />
        <p id={`${id}-count`} className="self-end text-xs text-muted-foreground tabular-nums">
          {`${choice.message.length}/${GIFT_MESSAGE_MAX}`}
        </p>
      </div>
      <fieldset className="flex min-w-0 flex-col gap-3">
        <legend className="mb-3 text-sm font-medium">When should we send it?</legend>
        <div className="grid gap-3 sm:grid-cols-2">
          <label className={CHOICE}>
            <input
              type="radio"
              name="send-gift-card"
              checked={choice.day === null}
              onChange={() => onChange({ ...choice, day: null })}
              className="mt-0.5 size-4 shrink-0 accent-primary"
            />
            <span className="text-sm font-medium">Right after I pay</span>
          </label>
          <label className={CHOICE}>
            <input
              type="radio"
              name="send-gift-card"
              checked={choice.day !== null}
              disabled={!window}
              onChange={() => window && onChange({ ...choice, day: window.earliest })}
              className="mt-0.5 size-4 shrink-0 accent-primary"
            />
            <span className="text-sm font-medium">On a later day</span>
          </label>
        </div>
      </fieldset>
      {choice.day !== null && window && (
        <div className="flex flex-col gap-2">
          <Label htmlFor={`${id}-day`}>Send it on</Label>
          <Input
            id={`${id}-day`}
            type="date"
            value={choice.day}
            min={window.earliest}
            max={window.latest}
            className="w-auto self-start"
            onChange={(event) =>
              event.target.value && onChange({ ...choice, day: event.target.value })
            }
          />
        </div>
      )}
    </section>
  );
}

type FlowerWindow = NonNullable<Quote["flower_window"]>;

function isSunday(day: string) {
  return new Date(`${day}T00:00:00`).getDay() === 0; // local midnight: no time-zone shift
}

/** The day a local florist brings the flowers; the server checks it again at checkout. */
function FlowerDay({
  window,
  day,
  closed,
  country,
  onChange,
}: {
  window: FlowerWindow;
  day: string;
  /** Florists there don't deliver on `day`. */
  closed: boolean;
  country: string;
  onChange: (day: string) => void;
}) {
  const id = useId();
  const hintId = useId();
  const errorId = useId();
  return (
    <section className="flex min-w-0 flex-col gap-5" aria-labelledby={`${id}-heading`}>
      <h2 id={`${id}-heading`} className="text-xl font-semibold">
        Flower delivery
      </h2>
      <div className="flex flex-col gap-2">
        <Label htmlFor={id}>Delivery date</Label>
        <Input
          id={id}
          type="date"
          value={day}
          min={window.earliest}
          max={window.latest}
          required
          className="w-auto self-start"
          aria-invalid={closed || undefined}
          aria-describedby={closed ? `${hintId} ${errorId}` : hintId}
          onChange={(event) => event.target.value && onChange(event.target.value)}
        />
        <p id={hintId} className="text-sm text-muted-foreground">
          {`A local florist delivers your flowers on this day${
            window.delivers_on_sundays ? "." : `, any day but Sunday in ${country}.`
          } Anything else in your order ships separately.`}
        </p>
        {closed && (
          <p id={errorId} role="alert" className="text-sm text-destructive">
            {`Florists in ${country} don't deliver on Sundays. Pick another day.`}
          </p>
        )}
      </div>
    </section>
  );
}

/** The gift's card and packing slip. */
function GiftCard({
  gift,
  onChange,
}: {
  gift: NonNullable<GiftChoice>;
  onChange: (gift: GiftChoice) => void;
}) {
  const messageId = useId();
  const countId = useId();
  const hideId = useId();
  return (
    <section className="flex min-w-0 flex-col gap-5" aria-labelledby={`${messageId}-heading`}>
      <h2 id={`${messageId}-heading`} className="text-xl font-semibold">
        Gift message
      </h2>
      <div className="flex flex-col gap-2">
        <Label htmlFor={messageId}>Message for the card (optional)</Label>
        <Textarea
          id={messageId}
          value={gift.message}
          maxLength={GIFT_MESSAGE_MAX}
          rows={4}
          aria-describedby={countId}
          onChange={(event) => onChange({ ...gift, message: event.target.value })}
        />
        <p id={countId} className="self-end text-xs text-muted-foreground tabular-nums">
          {`${gift.message.length}/${GIFT_MESSAGE_MAX}`}
        </p>
      </div>
      <div className="flex items-start gap-3">
        <input
          id={hideId}
          type="checkbox"
          checked={gift.hidePrices}
          onChange={(event) => onChange({ ...gift, hidePrices: event.target.checked })}
          className="mt-0.5 size-4 shrink-0 accent-primary"
        />
        <Label htmlFor={hideId} className="font-normal">
          Leave prices off the packing slip
        </Label>
      </div>
    </section>
  );
}

function AddressLines({ address, country }: { address: Address; country: string }) {
  const street = [address.line1, address.line2].filter(Boolean).join(", ");
  const place = [address.city, address.region, address.postal_code].filter(Boolean).join(", ");
  return (
    <span className="flex min-w-0 flex-col text-sm">
      <span className="font-medium">{address.name}</span>
      <span className="break-words text-muted-foreground">{street}</span>
      <span className="break-words text-muted-foreground">{place}</span>
      <span className="text-muted-foreground">{country}</span>
    </span>
  );
}

const FIELDS = [
  { name: "name", label: "Full name", autoComplete: "shipping name", maxLength: 100 },
  { name: "line1", label: "Address", autoComplete: "shipping address-line1", maxLength: 200 },
  {
    name: "line2",
    label: "Apartment, suite, etc. (optional)",
    autoComplete: "shipping address-line2",
    maxLength: 200,
    optional: true,
  },
  { name: "city", label: "City", autoComplete: "shipping address-level2", maxLength: 100 },
  {
    name: "region",
    label: "State or province (optional)",
    autoComplete: "shipping address-level1",
    maxLength: 100,
    optional: true,
  },
  { name: "postal_code", label: "Postal code", autoComplete: "shipping postal-code", maxLength: 20 },
] as const;

function AddressForm({
  countries,
  forGift,
  onSaved,
  onCancel,
}: {
  countries: Country[];
  /** The address is the recipient's: say whose name goes on the box. */
  forGift: boolean;
  onSaved: (address: Address) => void;
  onCancel?: () => void;
}) {
  const formId = useId();
  const errorId = useId();
  const [pending, setPending] = useState(false);
  const [error, setError] = useState<string | null>(null);

  async function onSubmit(event: React.FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const form = new FormData(event.currentTarget);
    const field = (name: string) => String(form.get(name) ?? "");
    const body = {
      name: field("name"),
      line1: field("line1"),
      line2: field("line2") || null,
      city: field("city"),
      region: field("region") || null,
      postal_code: field("postal_code"),
      country: field("country") as Address["country"],
    };
    setPending(true);
    setError(null);
    try {
      const { data, error } = await api.POST("/api/addresses", { body });
      if (data) {
        onSaved(data);
        return; // this form unmounts
      }
      setError(errorMessage(error));
    } catch {
      setError(UNREACHABLE);
    }
    setPending(false);
  }

  return (
    <form
      className="flex flex-col gap-4 rounded-lg border p-4 sm:p-5"
      onSubmit={onSubmit}
      onInput={() => setError(null)}
      aria-label="New address"
      aria-describedby={error ? errorId : undefined}
    >
      <div className="grid gap-4 sm:grid-cols-2">
        {FIELDS.map((f) => (
          <div
            key={f.name}
            className={
              f.name === "name" || f.name === "line1" || f.name === "line2"
                ? "flex flex-col gap-2 sm:col-span-2"
                : "flex flex-col gap-2"
            }
          >
            <Label htmlFor={`${formId}-${f.name}`}>
              {forGift && f.name === "name" ? "Recipient's full name" : f.label}
            </Label>
            <Input
              id={`${formId}-${f.name}`}
              name={f.name}
              autoComplete={f.autoComplete}
              maxLength={f.maxLength}
              required={!("optional" in f)}
            />
          </div>
        ))}
        <div className="flex flex-col gap-2">
          <Label htmlFor={`${formId}-country`}>Country</Label>
          <NativeSelect
            id={`${formId}-country`}
            name="country"
            autoComplete="shipping country"
            required
            defaultValue=""
          >
            <option value="" disabled>
              Choose a country
            </option>
            {countries.map((c) => (
              <option key={c.code} value={c.code}>
                {c.name}
              </option>
            ))}
          </NativeSelect>
        </div>
      </div>
      {error && (
        <p id={errorId} role="alert" className="text-sm text-destructive">
          {error}
        </p>
      )}
      <div className="flex flex-wrap gap-3">
        <Button type="submit" disabled={pending}>
          {pending ? "Saving…" : "Save address"}
        </Button>
        {onCancel && (
          <Button type="button" variant="ghost" onClick={onCancel} disabled={pending}>
            Cancel
          </Button>
        )}
      </div>
    </form>
  );
}

function OrderSummary({
  cart,
  ships,
  quoted,
  waiting,
  children,
}: {
  cart: Cart;
  /** False for e-gift cards alone: there is no shipping to show. */
  ships: boolean;
  quoted: QuoteState | null;
  waiting: boolean;
  /** The gift card code, below the total. */
  children: React.ReactNode;
}) {
  const quote = quoted?.quote;
  // The quote's own copy of the cart when there is one, so every number comes from one answer.
  const shown = quote?.cart ?? cart;
  const lines = shown.lines.filter((line) => line.available);
  const skipped = shown.lines.length - lines.length;

  return (
    <aside className="flex flex-col gap-4 rounded-xl border bg-card p-5" aria-label="Order summary">
      <h2 className="font-semibold">Order summary</h2>
      <ul className="flex flex-col gap-2 text-sm">
        {lines.map((line) => (
          <li key={line.id} className="flex items-baseline justify-between gap-4">
            <span className="min-w-0">
              {line.product.title}
              <span className="text-muted-foreground">{` × ${line.quantity}`}</span>
              {line.engraving && (
                <span className="block break-words text-muted-foreground">
                  {`Engraved: ${line.engraving}`}
                </span>
              )}
            </span>
            <span className="tabular-nums">{formatPrice(line.line_total_cents)}</span>
          </li>
        ))}
      </ul>
      {skipped > 0 && (
        <p className="text-sm text-muted-foreground">
          {`${skipped === 1 ? "One item is" : `${skipped} items are`} no longer available and won't be ordered.`}
        </p>
      )}
      <dl className="flex flex-col gap-2 border-t pt-4 text-sm">
        <Row term="Subtotal" value={formatPrice(shown.subtotal_cents)} />
        {shown.promo && (
          <Row
            term={`${shown.promo.code} (${shown.promo.percent_off}% off)`}
            value={`−${formatPrice(shown.discount_cents)}`}
          />
        )}
        {ships && (
          <Row
            term={quote && quote.deliveries > 1 ? `Shipping (${quote.deliveries} deliveries)` : "Shipping"}
            value={quote ? formatPrice(quote.shipping_cents) : waiting ? "…" : "Choose an address"}
            muted={!quote}
          />
        )}
        <div className="flex items-baseline justify-between gap-4 border-t pt-2">
          <dt className="text-base font-medium">Total</dt>
          <dd className="text-lg font-medium tabular-nums" aria-busy={waiting || undefined}>
            {quote ? formatPrice(quote.total_cents) : "-"}
          </dd>
        </div>
      </dl>
      {quoted?.error && (
        <p role="alert" className="text-sm text-destructive">
          {quoted.error}
        </p>
      )}
      {children}
    </aside>
  );
}

/** Paying with a gift card: the code, or what the applied one covers and what is left to pay. */
function PayWithGiftCard({
  applied,
  toPayCents,
  usable,
  mixed,
  pending,
  disabled,
  error,
  onApply,
  onRemove,
}: {
  applied: Quote["gift_card"];
  /** What the payment card still has to pay. */
  toPayCents: number;
  /** False when the cart has only e-gift cards: a gift card can't pay for those. */
  usable: boolean;
  /** The cart has e-gift cards next to other things. */
  mixed: boolean;
  pending: boolean;
  /** There is no total yet. */
  disabled: boolean;
  error: string | null;
  onApply: (code: string) => void;
  onRemove: () => void;
}) {
  const inputId = useId();
  const errorId = useId();
  const [code, setCode] = useState("");
  const rule = (
    <p className="text-sm text-muted-foreground">Gift cards can&apos;t pay for other gift cards.</p>
  );

  if (!usable) return rule;
  if (applied) {
    return (
      <div className="flex flex-col gap-3" aria-busy={pending || undefined}>
        <dl className="flex flex-col gap-2 text-sm">
          <div className="flex items-baseline justify-between gap-4">
            <dt className="flex min-w-0 flex-wrap items-baseline gap-x-2 text-muted-foreground">
              {`Gift card ending in ${applied.code_last4}`}
              <Button
                variant="link"
                size="sm"
                className="h-auto px-0 text-xs text-muted-foreground"
                aria-label="Remove gift card"
                disabled={pending}
                onClick={() => {
                  setCode("");
                  onRemove();
                }}
              >
                Remove
              </Button>
            </dt>
            <dd className="tabular-nums">{`−${formatPrice(applied.amount_cents)}`}</dd>
          </div>
          <div className="flex items-baseline justify-between gap-4 border-t pt-2">
            <dt className="text-base font-medium">Left to pay</dt>
            <dd className="text-lg font-medium tabular-nums">{formatPrice(toPayCents)}</dd>
          </div>
        </dl>
        {applied.left_cents > 0 && (
          <p className="text-sm text-muted-foreground">
            {`${formatPrice(applied.left_cents)} stays on your gift card for next time.`}
          </p>
        )}
        {mixed && rule}
      </div>
    );
  }
  return (
    <form
      className="flex flex-col gap-2 border-t pt-4"
      aria-label="Gift card"
      onSubmit={(event) => {
        event.preventDefault();
        if (code.trim()) onApply(code.trim());
      }}
    >
      <Label htmlFor={inputId}>Gift card code</Label>
      {/* The whole width: people check a 25-character code against their email. */}
      <Input
        id={inputId}
        value={code}
        onChange={(event) => setCode(event.target.value)}
        maxLength={GIFT_CODE_MAX}
        autoComplete="off"
        autoCapitalize="characters"
        spellCheck={false}
        aria-invalid={error ? true : undefined}
        aria-describedby={error ? errorId : undefined}
      />
      {error && (
        <p id={errorId} role="alert" className="text-sm text-destructive">
          {error}
        </p>
      )}
      <Button type="submit" variant="outline" disabled={disabled || pending || !code.trim()}>
        Apply
      </Button>
    </form>
  );
}

function Row({ term, value, muted }: { term: string; value: string; muted?: boolean }) {
  return (
    <div className="flex items-baseline justify-between gap-4">
      <dt className="min-w-0 text-muted-foreground">{term}</dt>
      <dd className={muted ? "text-right text-muted-foreground" : "tabular-nums"}>{value}</dd>
    </div>
  );
}

function AddressesSkeleton() {
  return (
    <div className="flex flex-col gap-3" aria-hidden>
      {[0, 1].map((i) => (
        <div key={i} className="h-24 animate-pulse rounded-lg bg-muted" />
      ))}
    </div>
  );
}

function CheckoutSkeleton() {
  return (
    <div className="grid gap-10 lg:grid-cols-[minmax(0,1fr)_22rem]" aria-hidden>
      <AddressesSkeleton />
      <div className="h-64 animate-pulse rounded-xl bg-muted" />
    </div>
  );
}
