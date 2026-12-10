"use client";

import { Minus, Plus } from "lucide-react";
import Image from "next/image";
import Link from "next/link";
import { useState } from "react";

import { type CartLine, MAX_LINE_QUANTITY, useCart } from "@/components/cart-provider";
import { Button } from "@/components/ui/button";
import { formatPrice } from "@/lib/money";

export function CartView() {
  const { state } = useCart();

  if (state.status === "loading") return <CartSkeleton />;
  if (state.status === "error") {
    return (
      <p role="alert" className="text-muted-foreground">
        We couldn&apos;t load your cart. Please try again in a moment.
      </p>
    );
  }

  const { cart } = state;
  if (cart.lines.length === 0) {
    return (
      <div className="flex flex-col items-start gap-4">
        <p className="text-muted-foreground">Your cart is empty.</p>
        <Button asChild>
          <Link href="/">Browse gifts</Link>
        </Button>
      </div>
    );
  }

  return (
    <div className="grid gap-8 lg:grid-cols-[minmax(0,1fr)_20rem] lg:items-start">
      <ul className="flex flex-col divide-y border-y">
        {cart.lines.map((line) => (
          <CartLineRow key={line.id} line={line} />
        ))}
      </ul>
      <aside className="flex flex-col gap-4 rounded-xl border bg-card p-5" aria-label="Summary">
        <dl className="flex items-baseline justify-between gap-4">
          <dt className="text-muted-foreground">
            {`Subtotal (${cart.item_count} ${cart.item_count === 1 ? "item" : "items"})`}
          </dt>
          <dd className="text-lg font-medium tabular-nums">{formatPrice(cart.subtotal_cents)}</dd>
        </dl>
        <p className="text-sm text-muted-foreground">Shipping is calculated at checkout.</p>
        <Button size="lg" disabled>
          Checkout
        </Button>
        <p className="text-sm text-muted-foreground">Checkout opens soon.</p>
      </aside>
    </div>
  );
}

function CartLineRow({ line }: { line: CartLine }) {
  const { setQuantity, remove } = useCart();
  const [pending, setPending] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const { product } = line;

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
                aria-label={`One fewer ${product.title}`}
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
                aria-label={`One more ${product.title}`}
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
            aria-label={`Remove ${product.title}`}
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
