"use client";

import { Minus, Plus } from "lucide-react";
import Image from "next/image";
import Link from "next/link";
import { useId, useState } from "react";

import { type Cart, type CartLine, MAX_LINE_QUANTITY, useCart } from "@/components/cart-provider";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { formatPrice } from "@/lib/money";

export function CartView() {
  const { state, notice } = useCart();

  if (state.status === "loading") return <CartSkeleton />;
  if (state.status === "error") {
    return (
      <p role="alert" className="text-muted-foreground">
        We couldn&apos;t load your cart. Please try again in a moment.
      </p>
    );
  }

  const { cart } = state;
  const shown = notice && (
    <p role="status" className="rounded-lg border bg-muted/50 p-3 text-sm">
      {notice}
    </p>
  );
  if (cart.lines.length === 0) {
    return (
      <div className="flex flex-col items-start gap-4">
        {shown}
        <p className="text-muted-foreground">Your cart is empty.</p>
        <Button asChild>
          <Link href="/">Browse gifts</Link>
        </Button>
      </div>
    );
  }

  return (
    <div className="flex flex-col gap-6">
      {shown}
      <div className="grid gap-8 lg:grid-cols-[minmax(0,1fr)_20rem] lg:items-start">
        <ul className="flex flex-col divide-y border-y">
          {cart.lines.map((line) => (
            <CartLineRow key={line.id} line={line} />
          ))}
        </ul>
        <Summary cart={cart} />
      </div>
    </div>
  );
}

function Summary({ cart }: { cart: Cart }) {
  const { removePromo } = useCart();
  const sold = cart.lines.filter((line) => line.available);
  const hasGiftCards = sold.some((line) => line.product.fulfillment === "digital");
  const ships = sold.some((line) => line.product.fulfillment !== "digital");
  const [removing, setRemoving] = useState(false);
  const [removeError, setRemoveError] = useState<string | null>(null);

  async function onRemove() {
    setRemoving(true);
    setRemoveError(null);
    setRemoveError(await removePromo());
    setRemoving(false);
  }

  return (
    <aside className="flex flex-col gap-4 rounded-xl border bg-card p-5" aria-label="Summary">
      <dl className="flex flex-col gap-2">
        <div className="flex items-baseline justify-between gap-4">
          <dt className="text-muted-foreground">
            {`Subtotal (${cart.item_count} ${cart.item_count === 1 ? "item" : "items"})`}
          </dt>
          <dd className="tabular-nums">{formatPrice(cart.subtotal_cents)}</dd>
        </div>
        {cart.promo && (
          <div className="flex items-baseline justify-between gap-4">
            <dt className="flex min-w-0 items-baseline gap-2 text-muted-foreground">
              <span className="truncate">{`${cart.promo.code} (${cart.promo.percent_off}% off)`}</span>
              <Button
                variant="link"
                size="sm"
                className="h-auto px-0 text-xs text-muted-foreground"
                aria-label={`Remove code ${cart.promo.code}`}
                disabled={removing}
                onClick={onRemove}
              >
                Remove
              </Button>
            </dt>
            <dd className="tabular-nums">{`−${formatPrice(cart.discount_cents)}`}</dd>
          </div>
        )}
        <div className="flex items-baseline justify-between gap-4 border-t pt-2">
          <dt className="font-medium">Total</dt>
          <dd className="text-lg font-medium tabular-nums">
            {formatPrice(cart.items_total_cents)}
          </dd>
        </div>
      </dl>
      {removeError && (
        <p role="alert" className="text-sm text-destructive">
          {removeError}
        </p>
      )}
      {!cart.promo && <PromoForm />}
      {cart.promo && hasGiftCards && (
        <p className="text-sm text-muted-foreground">
          Promo codes don&apos;t apply to gift cards.
        </p>
      )}
      <p className="text-sm text-muted-foreground">
        {hasGiftCards && !ships
          ? "Sent by email, so there's no shipping."
          : "Shipping is calculated at checkout."}
      </p>
      <Button size="lg" asChild>
        <Link href="/checkout">Checkout</Link>
      </Button>
    </aside>
  );
}

function PromoForm() {
  const { applyPromo } = useCart();
  const inputId = useId();
  const errorId = useId();
  const [code, setCode] = useState("");
  const [pending, setPending] = useState(false);
  const [error, setError] = useState<string | null>(null);

  async function onSubmit(event: React.FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (!code.trim()) return;
    setPending(true);
    setError(null);
    // On success the cart has a promo and this form unmounts; only a failure needs state here.
    const message = await applyPromo(code);
    if (message) {
      setError(message);
      setPending(false);
    }
  }

  return (
    <form className="flex flex-col gap-2" onSubmit={onSubmit}>
      <Label htmlFor={inputId}>Promo code</Label>
      <div className="flex gap-2">
        <Input
          id={inputId}
          value={code}
          onChange={(event) => setCode(event.target.value)}
          maxLength={32}
          autoComplete="off"
          autoCapitalize="characters"
          spellCheck={false}
          aria-invalid={error ? true : undefined}
          aria-describedby={error ? errorId : undefined}
        />
        <Button type="submit" variant="outline" disabled={pending || !code.trim()}>
          Apply
        </Button>
      </div>
      {error && (
        <p id={errorId} role="alert" className="text-sm text-destructive">
          {error}
        </p>
      )}
    </form>
  );
}

function CartLineRow({ line }: { line: CartLine }) {
  const { setQuantity, remove } = useCart();
  const [pending, setPending] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const { product } = line;
  // Two engravings of one product are two lines: say which one a button is for.
  const name = line.engraving ? `${product.title} engraved ${line.engraving}` : product.title;

  async function run(change: () => Promise<string | null>) {
    setPending(true);
    setError(null);
    const message = await change();
    // A removed line unmounts: only a row that is still here shows its error.
    setError(message);
    setPending(false);
  }

  return (
    <li className="flex gap-4 py-5">
      <Link
        href={`/p/${product.slug}`}
        className="w-24 shrink-0 self-start overflow-hidden rounded-lg border bg-muted sm:w-28"
        tabIndex={-1}
        aria-hidden
      >
        <Image
          src={product.image}
          alt=""
          width={112}
          height={84}
          className={line.available ? "h-auto w-full" : "h-auto w-full opacity-50 grayscale"}
        />
      </Link>
      <div className="flex min-w-0 flex-1 flex-col gap-3">
        <div className="flex items-start justify-between gap-4">
          <div className="flex min-w-0 flex-col gap-1">
            <Link
              href={`/p/${product.slug}`}
              className="font-medium hover:underline underline-offset-4"
            >
              {product.title}
            </Link>
            {line.engraving && (
              <p className="break-words text-sm">{`Engraved: ${line.engraving}`}</p>
            )}
            <p className="text-sm text-muted-foreground">
              {line.available
                ? `${formatPrice(product.price_cents)}${product.is_pair ? " for the pair" : ""}`
                : "No longer available"}
            </p>
          </div>
          {line.available && (
            <p className="font-medium tabular-nums">{formatPrice(line.line_total_cents)}</p>
          )}
        </div>
        <div className="flex flex-wrap items-center gap-3">
          {line.available && (
            <div className="flex items-center rounded-md border" role="group" aria-label="Quantity">
              <Button
                variant="ghost"
                size="icon-sm"
                aria-label={`One fewer ${name}`}
                disabled={pending || line.quantity <= 1}
                onClick={() => run(() => setQuantity(line.id, line.quantity - 1))}
              >
                <Minus />
              </Button>
              <span className="w-8 text-center text-sm tabular-nums" aria-live="polite">
                {line.quantity}
              </span>
              <Button
                variant="ghost"
                size="icon-sm"
                aria-label={`One more ${name}`}
                disabled={pending || line.quantity >= MAX_LINE_QUANTITY}
                onClick={() => run(() => setQuantity(line.id, line.quantity + 1))}
              >
                <Plus />
              </Button>
            </div>
          )}
          <Button
            variant="link"
            size="sm"
            className="px-0 text-muted-foreground"
            aria-label={`Remove ${name}`}
            disabled={pending}
            onClick={() => run(() => remove(line.id))}
          >
            Remove
          </Button>
        </div>
        {error && (
          <p role="alert" className="text-sm text-destructive">
            {error}
          </p>
        )}
      </div>
    </li>
  );
}

function CartSkeleton() {
  return (
    <div className="flex flex-col divide-y border-y" aria-hidden>
      {[0, 1].map((i) => (
        <div key={i} className="flex gap-4 py-5">
          <div className="aspect-[4/3] w-24 animate-pulse rounded-lg bg-muted sm:w-28" />
          <div className="flex flex-1 flex-col gap-2">
            <div className="h-4 w-1/2 animate-pulse rounded bg-muted" />
            <div className="h-4 w-20 animate-pulse rounded bg-muted" />
          </div>
        </div>
      ))}
    </div>
  );
}
