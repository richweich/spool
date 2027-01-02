"use client";

import { ChevronRight, Flower2 } from "lucide-react";
import Link from "next/link";
import { useEffect, useState } from "react";

import { AdminGate } from "@/components/admin/admin-gate";
import { formatDay, fromNow, ruleName } from "@/components/admin/format";
import { api } from "@/lib/api/client";
import type { components } from "@/lib/api/schema";
import { formatPrice } from "@/lib/money";

export type QueuedReview = components["schemas"]["QueuedReview"];

// Due this soon: shown in red, it needs a person today.
export const URGENT_MS = 24 * 60 * 60 * 1000;

type State =
  | { status: "loading" }
  | { status: "denied"; code: 401 | 403 }
  | { status: "error" }
  | { status: "loaded"; reviews: QueuedReview[]; now: number };

/** Orders waiting for a person, the most urgent first (the API sorts them: admin_reviews.py). */
export function ReviewQueue() {
  const [state, setState] = useState<State>({ status: "loading" });

  useEffect(() => {
    const controller = new AbortController();
    api
      .GET("/api/admin/reviews", { signal: controller.signal })
      .then(({ data, response }) => {
        if (response.status === 401 || response.status === 403) {
          setState({ status: "denied", code: response.status });
        } else {
          setState(data ? { status: "loaded", reviews: data, now: Date.now() } : { status: "error" });
        }
      })
      .catch(() => {
        if (!controller.signal.aborted) setState({ status: "error" });
      });
    return () => controller.abort();
  }, []);

  if (state.status === "loading") return <QueueSkeleton />;
  if (state.status === "denied") return <AdminGate status={state.code} next="/admin/reviews" />;
  if (state.status === "error") {
    return (
      <p role="alert" className="text-muted-foreground">
        We couldn&apos;t load the reviews. Please try again in a moment.
      </p>
    );
  }
  if (state.reviews.length === 0) {
    return (
      <p className="text-muted-foreground">
        Nothing to review. Orders PayGuard holds show up here.
      </p>
    );
  }
  return (
    <div className="flex flex-col gap-3">
      <p className="text-sm text-muted-foreground">
        {`${state.reviews.length} waiting, the most urgent first. Nobody deciding by the due time means the store rejects it.`}
      </p>
      <ul className="flex flex-col divide-y rounded-xl border">
        {state.reviews.map((review) => (
          <QueueRow key={review.order_id} review={review} now={state.now} />
        ))}
      </ul>
    </div>
  );
}

function QueueRow({ review, now }: { review: QueuedReview; now: number }) {
  const urgent = new Date(review.due_at).getTime() - now < URGENT_MS;
  const reasons = review.fallback_used ? ["PayGuard didn't answer"] : review.rules_fired.map(ruleName);
  return (
    <li>
      <Link
        href={`/admin/reviews/${review.order_id}`}
        className="grid grid-cols-[minmax(0,1fr)_auto] items-center gap-x-4 gap-y-1 p-4 transition-colors hover:bg-muted/50 focus-visible:bg-muted/50 focus-visible:outline-none sm:grid-cols-[9rem_minmax(0,1fr)_auto_auto]"
      >
        <div className="col-span-2 flex items-baseline gap-2 sm:col-span-1 sm:flex-col sm:gap-0.5">
          <span className={urgent ? "font-medium text-destructive" : "font-medium"}>
            {`Due ${fromNow(review.due_at, now)}`}
          </span>
          <span className="text-xs text-muted-foreground">{formatDay(review.due_at)}</span>
        </div>
        <div className="flex min-w-0 flex-col gap-1">
          <span className="truncate text-sm font-medium">{review.customer_email}</span>
          <span className="flex flex-wrap items-center gap-1.5">
            {reasons.map((reason) => (
              <span key={reason} className="rounded-md bg-muted px-1.5 py-0.5 text-xs text-muted-foreground">
                {reason}
              </span>
            ))}
            {review.flowers_on && (
              <span className="inline-flex items-center gap-1 rounded-md bg-muted px-1.5 py-0.5 text-xs text-muted-foreground">
                <Flower2 className="size-3" aria-hidden />
                {`Flowers ${formatDay(review.flowers_on)}`}
              </span>
            )}
          </span>
        </div>
        <div className="flex flex-col items-end text-right text-sm">
          <span className="font-medium tabular-nums">{formatPrice(review.total_cents)}</span>
          {review.gift_cards_cents > 0 && (
            <span className="text-xs text-muted-foreground">
              {`${formatPrice(review.gift_cards_cents)} in gift cards`}
            </span>
          )}
          {review.countries.length > 0 && (
            <span className="text-xs text-muted-foreground">{`to ${review.countries.join(", ")}`}</span>
          )}
        </div>
        <ChevronRight className="hidden size-4 text-muted-foreground sm:block" aria-hidden />
      </Link>
    </li>
  );
}

function QueueSkeleton() {
  return (
    <ul className="flex flex-col divide-y rounded-xl border" aria-hidden>
      {[0, 1, 2].map((row) => (
        <li key={row} className="flex items-center gap-4 p-4">
          <div className="h-10 w-32 animate-pulse rounded-md bg-muted" />
          <div className="h-10 flex-1 animate-pulse rounded-md bg-muted" />
          <div className="h-10 w-20 animate-pulse rounded-md bg-muted" />
        </li>
      ))}
    </ul>
  );
}
