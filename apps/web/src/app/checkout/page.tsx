import type { Metadata } from "next";

import { CheckoutView } from "@/components/checkout-view";

export const metadata: Metadata = { title: "Checkout" };

// Like /cart: everything here belongs to the signed-in customer, so the browser loads it.
export default function CheckoutPage() {
  return (
    <section className="mx-auto flex w-full max-w-6xl flex-col gap-8 px-4 py-12 sm:px-6 sm:py-16">
      <h1 className="font-display text-4xl font-semibold tracking-tight">Checkout</h1>
      <CheckoutView />
    </section>
  );
}
