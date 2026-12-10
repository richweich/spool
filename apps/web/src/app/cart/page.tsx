import type { Metadata } from "next";

import { CartView } from "@/components/cart-view";

export const metadata: Metadata = { title: "Your cart" };

// The cart lives behind the visitor's cookies, so the browser loads it (CartProvider), not the
// server render: the page itself is static.
export default function CartPage() {
  return (
    <section className="mx-auto flex w-full max-w-6xl flex-col gap-8 px-4 py-12 sm:px-6 sm:py-16">
      <h1 className="font-display text-4xl font-semibold tracking-tight">Your cart</h1>
      <CartView />
    </section>
  );
}
