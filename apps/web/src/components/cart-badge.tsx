"use client";

import { ShoppingBag } from "lucide-react";
import Link from "next/link";

import { useCart } from "@/components/cart-provider";
import { Button } from "@/components/ui/button";

export function CartBadge() {
  const { state } = useCart();
  const count = state.status === "ready" ? state.cart.item_count : 0;
  const label = count === 1 ? "Cart, 1 item" : `Cart, ${count} items`;

  return (
    <Button asChild variant="ghost" size="icon" className="relative">
      <Link href="/cart" aria-label={state.status === "ready" ? label : "Cart"}>
        <ShoppingBag aria-hidden className="size-5" />
        {count > 0 && (
          <span
            aria-hidden
            className="absolute top-0.5 right-0.5 flex h-4 min-w-4 items-center justify-center rounded-full bg-primary px-1 text-[10px] leading-none font-semibold text-primary-foreground tabular-nums"
          >
            {count > 99 ? "99+" : count}
          </span>
        )}
      </Link>
    </Button>
  );
}
