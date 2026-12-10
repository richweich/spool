"use client";

import Link from "next/link";
import { useState } from "react";

import { useCart } from "@/components/cart-provider";
import { Button } from "@/components/ui/button";

type Outcome = { kind: "added" } | { kind: "error"; message: string } | null;

export function AddToCart({ productId }: { productId: string }) {
  const { add } = useCart();
  const [pending, setPending] = useState(false);
  const [outcome, setOutcome] = useState<Outcome>(null);

  async function onClick() {
    setPending(true);
    setOutcome(null);
    const error = await add(productId);
    setOutcome(error ? { kind: "error", message: error } : { kind: "added" });
    setPending(false);
  }

  return (
    <div className="flex flex-col gap-3">
      <Button size="lg" className="w-full sm:w-fit" onClick={onClick} disabled={pending}>
        {pending ? "Adding…" : "Add to cart"}
      </Button>
      {/* Always rendered, so screen readers announce what appears in it. */}
      <div role="status" className="min-h-5 text-sm">
        {outcome?.kind === "added" && (
          <p>
            Added to your cart.{" "}
            <Link href="/cart" className="font-medium underline underline-offset-4">
              View cart
            </Link>
          </p>
        )}
        {outcome?.kind === "error" && <p className="text-destructive">{outcome.message}</p>}
      </div>
    </div>
  );
}
