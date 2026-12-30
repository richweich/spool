"use client";

import Link from "next/link";
import { useId, useState } from "react";

import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { api } from "@/lib/api/client";
import { errorMessage, UNREACHABLE } from "@/lib/api/errors";
import type { components } from "@/lib/api/schema";
import { GIFT_CODE_MAX } from "@/lib/gift-code";
import { formatPrice } from "@/lib/money";

type Balance = components["schemas"]["GiftCardBalance"];

/** What a gift card is still worth. Works without an account: whoever got one may have none. */
export function GiftCardBalance() {
  const inputId = useId();
  const errorId = useId();
  const [code, setCode] = useState("");
  const [pending, setPending] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [balance, setBalance] = useState<Balance | null>(null);

  async function onSubmit(event: React.FormEvent<HTMLFormElement>) {
    event.preventDefault();
    setPending(true);
    setError(null);
    setBalance(null);
    try {
      const { data, error } = await api.POST("/api/gift-cards/balance", {
        body: { code: code.trim() },
      });
      if (data) setBalance(data);
      else setError(errorMessage(error));
    } catch {
      setError(UNREACHABLE);
    }
    setPending(false);
  }

  return (
    <section className="mx-auto flex w-full max-w-sm flex-1 flex-col gap-8 px-4 py-16">
      <div className="flex flex-col gap-2">
        <h1 className="font-display text-3xl font-semibold tracking-tight">Gift card balance</h1>
        <p className="text-sm text-muted-foreground">The code is in the email the card came with.</p>
      </div>
      <form
        className="flex flex-col gap-5"
        aria-label="Gift card balance"
        onSubmit={onSubmit}
        // Another code: the answer on screen is no longer about the one in the field.
        onInput={() => {
          setError(null);
          setBalance(null);
        }}
      >
        <div className="flex flex-col gap-2">
          <Label htmlFor={inputId}>Gift card code</Label>
          <Input
            id={inputId}
            value={code}
            onChange={(event) => setCode(event.target.value)}
            maxLength={GIFT_CODE_MAX}
            autoComplete="off"
            autoCapitalize="characters"
            spellCheck={false}
            required
            aria-invalid={error ? true : undefined}
            aria-describedby={error ? errorId : undefined}
          />
          {error && (
            <p id={errorId} role="alert" className="text-sm text-destructive">
              {error}
            </p>
          )}
        </div>
        <Button type="submit" size="lg" disabled={pending || !code.trim()}>
          {pending ? "Checking…" : "Check balance"}
        </Button>
      </form>
      <div role="status">
        {balance && (
          <div className="flex flex-col gap-3 rounded-xl border bg-card p-5">
            <div className="flex items-baseline justify-between gap-4">
              <span className="text-sm text-muted-foreground">
                {`Card ending in ${balance.code_last4}`}
              </span>
              <span className="text-2xl font-medium tabular-nums">
                {formatPrice(balance.balance_cents)}
              </span>
            </div>
            {balance.held_cents > 0 && (
              <p className="text-sm text-muted-foreground">
                {`Another ${formatPrice(balance.held_cents)} is held for an order that isn't paid yet. If that order doesn't go through, it comes back.`}
              </p>
            )}
            {balance.balance_cents > 0 && (
              <p className="text-sm text-muted-foreground">
                Enter the code at checkout to use it.{" "}
                <Link
                  href="/"
                  className="font-medium whitespace-nowrap text-foreground underline underline-offset-4"
                >
                  Browse gifts
                </Link>
              </p>
            )}
          </div>
        )}
      </div>
    </section>
  );
}
