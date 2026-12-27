"use client";

import Link from "next/link";
import { useId, useState } from "react";

import { useCart } from "@/components/cart-provider";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";

/** Mirrors store-api's ENGRAVING_MAX; the server checks it, and which characters can be cut. */
export const ENGRAVING_MAX = 30;

type Outcome = { kind: "added" } | { kind: "error"; message: string } | null;

/** The engraving, for products that take one, and "Add to cart". */
export function AddToCart({
  productId,
  engravable = false,
  isPair = false,
}: {
  productId: string;
  engravable?: boolean;
  isPair?: boolean;
}) {
  const { add } = useCart();
  const [pending, setPending] = useState(false);
  const [outcome, setOutcome] = useState<Outcome>(null);
  const engravingId = useId();
  const hintId = useId();
  const outcomeId = useId();
  const failed = outcome?.kind === "error";

  async function onSubmit(event: React.FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const engraving = new FormData(event.currentTarget).get("engraving");
    setPending(true);
    setOutcome(null);
    const error = await add(productId, engraving ? String(engraving) : undefined);
    setOutcome(error ? { kind: "error", message: error } : { kind: "added" });
    setPending(false);
  }

  return (
    <form className="flex flex-col gap-5" onSubmit={onSubmit} aria-label="Add to cart">
      {engravable && (
        <div className="flex flex-col gap-2">
          <Label htmlFor={engravingId}>Engraving (optional)</Label>
          {/* Not controlled: what is typed before the page has loaded stays. */}
          <Input
            id={engravingId}
            name="engraving"
            maxLength={ENGRAVING_MAX}
            autoComplete="off"
            className="max-w-sm"
            aria-invalid={failed || undefined}
            aria-describedby={failed ? `${hintId} ${outcomeId}` : hintId}
            onChange={() => setOutcome(null)}
          />
          <p id={hintId} className="text-sm text-muted-foreground">
            {`Up to ${ENGRAVING_MAX} letters, numbers and punctuation.${
              isPair ? " Both pieces get the same text." : ""
            }`}
          </p>
        </div>
      )}
      <div className="flex flex-col gap-3">
        <Button type="submit" size="lg" className="w-full sm:w-fit" disabled={pending}>
          {pending ? "Adding…" : "Add to cart"}
        </Button>
        {/* Always rendered, so screen readers announce what appears in it. */}
        <div id={outcomeId} role="status" className="min-h-5 text-sm">
          {outcome?.kind === "added" && (
            <p>
              Added to your cart.{" "}
              <Link href="/cart" className="font-medium underline underline-offset-4">
                View cart
              </Link>
            </p>
          )}
          {failed && <p className="text-destructive">{outcome.message}</p>}
        </div>
      </div>
    </form>
  );
}
