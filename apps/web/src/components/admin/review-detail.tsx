"use client";

import { AlertTriangle, ArrowLeft } from "lucide-react";
import Link from "next/link";
import { useEffect, useId, useState } from "react";

import { AdminGate } from "@/components/admin/admin-gate";
import {
  BLOCK_KINDS,
  type BlockKind,
  blockKindName,
  cardBrand,
  duration,
  formatDay,
  formatMoment,
  fromNow,
  ruleName,
} from "@/components/admin/format";
import { Button } from "@/components/ui/button";
import { Label } from "@/components/ui/label";
import { Textarea } from "@/components/ui/textarea";
import { api } from "@/lib/api/client";
import type { components } from "@/lib/api/schema";
import { formatPrice } from "@/lib/money";

export type Review = components["schemas"]["ReviewDetail"];
type Decision = "approve" | "reject";

type State =
  | { status: "loading" }
  | { status: "denied"; code: 401 | 403 }
  | { status: "missing" }
  | { status: "error" }
  | { status: "loaded"; review: Review; now: number };

/**
 * What the order ended as, in the reviewer's words. Usually what they decided; not always: the
 * provider has the last word (an approve whose hold ran out, a reject of money already taken).
 */
export function outcome(review: Review): string {
  if (review.order_status === "paid") {
    const next = [
      review.shipments.length > 0 && "it ships",
      review.gift_cards.length > 0 && "its e-gift cards go out",
    ].filter(Boolean);
    return next.length > 0 ? `The order is paid: ${next.join(" and ")}.` : "The order is paid.";
  }
  if (review.order_status === "canceled") {
    return "The order is canceled and the hold released. The customer was told we couldn't confirm it.";
  }
  return `The order is ${review.order_status.replaceAll("_", " ")}.`;
}

/** The order's number, as the customer sees it at checkout and in emails (`emails.order_number`). */
export function orderNumber(orderId: string): string {
  return orderId.slice(0, 8);
}

export function ReviewDetail({ orderId }: { orderId: string }) {
  const [state, setState] = useState<State>({ status: "loading" });
  const [notice, setNotice] = useState<string | null>(null);

  // Bumped after a decision: the effect loads the review again, as it is now.
  const [version, setVersion] = useState(0);

  useEffect(() => {
    const controller = new AbortController();
    api
      .GET("/api/admin/reviews/{order_id}", {
        params: { path: { order_id: orderId } },
        signal: controller.signal,
      })
      .then(({ data, response }) => {
        if (response.status === 401 || response.status === 403) {
          setState({ status: "denied", code: response.status });
        } else if (response.status === 404 || response.status === 422) {
          setState({ status: "missing" }); // 422: not an order ID at all
        } else {
          setState(data ? { status: "loaded", review: data, now: Date.now() } : { status: "error" });
        }
      })
      .catch(() => {
        if (!controller.signal.aborted) setState({ status: "error" });
      });
    return () => controller.abort();
  }, [orderId, version]);

  const back = (
    <Link
      href="/admin/reviews"
      className="inline-flex items-center gap-1.5 self-start text-sm text-muted-foreground underline-offset-4 hover:text-foreground hover:underline"
    >
      <ArrowLeft className="size-4" aria-hidden />
      All reviews
    </Link>
  );

  if (state.status === "loading") return <DetailSkeleton />;
  if (state.status === "denied") {
    return <AdminGate status={state.code} next={`/admin/reviews/${orderId}`} />;
  }
  if (state.status === "missing" || state.status === "error") {
    return (
      <div className="flex flex-col gap-4">
        {back}
        <p role="alert" className="text-muted-foreground">
          {state.status === "missing"
            ? "There's no review for this order."
            : "We couldn't load this review. Please try again in a moment."}
        </p>
      </div>
    );
  }

  const { review, now } = state;
  return (
    <div className="flex flex-col gap-8">
      <div className="flex flex-col gap-3">
        {back}
        <h1 className="font-display text-4xl font-semibold tracking-tight">
          Order <span className="font-mono">{orderNumber(review.order_id)}</span>
        </h1>
        <Status review={review} now={now} />
      </div>
      {notice && (
        <p role="status" className="rounded-lg border bg-muted/50 p-3 text-sm">
          {notice}
        </p>
      )}
      {/* minmax(0, …): a long email or address wraps or truncates instead of widening the page. */}
      <div className="grid grid-cols-[minmax(0,1fr)] gap-8 lg:grid-cols-[minmax(0,1fr)_22rem] lg:items-start">
        <div className="flex min-w-0 flex-col gap-8">
          <WhyHeld review={review} />
          <OrderSection review={review} />
          <Deliveries review={review} />
        </div>
        <div className="flex min-w-0 flex-col gap-6">
          {review.decision === null ? (
            <DecideForm
              orderId={review.order_id}
              blockable={review.blockable}
              onDecided={(message) => {
                setNotice(message);
                setVersion((current) => current + 1);
              }}
            />
          ) : (
            <Decided review={review} />
          )}
          <Customer review={review} />
          <Payment review={review} />
        </div>
      </div>
    </div>
  );
}

function Status({ review, now }: { review: Review; now: number }) {
  if (review.decision !== null) {
    const verb = review.decision === "approve" ? "Approved" : "Rejected";
    const who = review.decided_by ?? "the store, at the deadline";
    return (
      <p className="text-muted-foreground">
        {`${verb} by ${who} on ${formatMoment(review.decided_at ?? review.opened_at)}.`}
      </p>
    );
  }
  const flowersFirst = review.due_at !== review.decide_by;
  return (
    <p className="text-muted-foreground">
      {`Held ${formatMoment(review.opened_at)}. Decide by ${formatMoment(review.due_at)} (${fromNow(review.due_at, now)})`}
      {flowersFirst
        ? ", when the florist needs the flowers confirmed."
        : ". After that the store rejects it itself."}
    </p>
  );
}

function Section({ title, children }: { title: string; children: React.ReactNode }) {
  return (
    <section className="flex flex-col gap-3" aria-label={title}>
      <h2 className="text-lg font-semibold">{title}</h2>
      {children}
    </section>
  );
}

function WhyHeld({ review }: { review: Review }) {
  const risk = review.risk;
  return (
    <Section title="Why it's held">
      {risk === null ? (
        <p className="text-muted-foreground">No risk decision was recorded for this order.</p>
      ) : (
        <div className="flex flex-col gap-3 rounded-xl border bg-card p-5">
          {risk.fallback_used && (
            <p className="flex items-start gap-2 text-sm">
              <AlertTriangle className="mt-0.5 size-4 shrink-0 text-destructive" aria-hidden />
              {`PayGuard didn't answer (${risk.fallback_reason ?? "unknown"}), so the store's fallback held it. No rule looked at this order.`}
            </p>
          )}
          {risk.reasons.length > 0 && (
            <ul className="flex flex-col gap-2">
              {risk.reasons.map((reason) => (
                <li key={reason.rule} className="flex flex-col">
                  <span className="font-medium">{ruleName(reason.rule)}</span>
                  <span className="text-sm text-muted-foreground">{reason.detail}</span>
                </li>
              ))}
            </ul>
          )}
          <p className="text-xs text-muted-foreground">
            {[risk.score !== null && `Score ${risk.score.toFixed(2)}`, risk.model_version]
              .filter(Boolean)
              .join(" · ")}
          </p>
        </div>
      )}
    </Section>
  );
}

function Row({ label, value, strong }: { label: string; value: string; strong?: boolean }) {
  return (
    <div className="flex items-baseline justify-between gap-4">
      <dt className={strong ? "font-medium" : "text-muted-foreground"}>{label}</dt>
      <dd className={strong ? "font-medium tabular-nums" : "tabular-nums"}>{value}</dd>
    </div>
  );
}

function OrderSection({ review }: { review: Review }) {
  return (
    <Section title="Order">
      <div className="flex flex-col gap-4 rounded-xl border bg-card p-5">
        <ul className="flex flex-col gap-2">
          {review.items.map((item, index) => (
            <li key={`${item.title}-${index}`} className="flex items-baseline justify-between gap-4">
              <span className="min-w-0">
                {item.quantity > 1 ? `${item.quantity} × ${item.title}` : item.title}
              </span>
              <span className="tabular-nums">{formatPrice(item.quantity * item.unit_price_cents)}</span>
            </li>
          ))}
        </ul>
        <dl className="flex flex-col gap-2 border-t pt-4 text-sm">
          <Row label="Subtotal" value={formatPrice(review.subtotal_cents)} />
          {review.discount_cents > 0 && (
            <Row label="Discount" value={`−${formatPrice(review.discount_cents)}`} />
          )}
          <Row label="Shipping" value={formatPrice(review.shipping_cents)} />
          <Row label="Total" value={formatPrice(review.total_cents)} strong />
          {review.gift_card_cents > 0 && (
            <Row label="Paid with gift cards" value={formatPrice(review.gift_card_cents)} />
          )}
          <Row
            label={review.order_status === "in_review" ? "On the card, held" : "On the card"}
            value={formatPrice(review.card_amount_cents)}
          />
        </dl>
        {review.gift_cards.length > 0 && (
          <div className="flex flex-col gap-1 border-t pt-4 text-sm">
            <p className="font-medium">E-gift cards it buys</p>
            <p className="text-muted-foreground">
              Sent as soon as you approve, and spendable at once: money that can&apos;t be taken back once spent.
            </p>
            <ul className="mt-1 flex flex-col gap-1">
              {review.gift_cards.map((card, index) => (
                <li key={`${card.recipient_email}-${index}`} className="flex items-baseline justify-between gap-4">
                  <span className="min-w-0 truncate">{`To ${card.recipient_email}`}</span>
                  <span className="tabular-nums">{formatPrice(card.initial_cents)}</span>
                </li>
              ))}
            </ul>
          </div>
        )}
      </div>
    </Section>
  );
}

function Deliveries({ review }: { review: Review }) {
  if (review.shipments.length === 0) return null;
  return (
    <Section title="Deliveries">
      <ul className="flex flex-col gap-3">
        {review.shipments.map((shipment, index) => (
          <li key={index} className="flex flex-col gap-1 rounded-xl border bg-card p-5 text-sm">
            <p className="font-medium">
              {shipment.kind === "flowers" && shipment.delivery_date
                ? `Flowers for ${formatDay(shipment.delivery_date)}`
                : "Parcel"}
            </p>
            <p>{shipment.recipient_name}</p>
            <p className="text-muted-foreground">
              {[shipment.city, shipment.region, shipment.country].filter(Boolean).join(", ")}
            </p>
            {shipment.other_accounts_here > 0 && (
              <p className="mt-2 flex items-start gap-2">
                <AlertTriangle className="mt-0.5 size-4 shrink-0 text-destructive" aria-hidden />
                {`${shipment.other_accounts_here} other ${shipment.other_accounts_here === 1 ? "account has" : "accounts have"} had orders sent to this address.`}
              </p>
            )}
          </li>
        ))}
      </ul>
    </Section>
  );
}

function Customer({ review }: { review: Review }) {
  const { customer } = review;
  return (
    <Section title="Customer">
      <div className="flex flex-col gap-3 rounded-xl border bg-card p-5 text-sm">
        <div className="flex flex-col">
          <span className="truncate font-medium">{customer.email}</span>
          <span className="text-muted-foreground">
            {`Signed up ${duration(customer.signed_up_at, review.placed_at)} before this order`}
          </span>
        </div>
        {customer.other_orders.length === 0 ? (
          <p className="text-muted-foreground">No other orders.</p>
        ) : (
          <div className="flex flex-col gap-1">
            <p className="font-medium">Other orders</p>
            <ul className="flex flex-col gap-1">
              {customer.other_orders.map((order) => (
                <li key={order.order_id} className="flex items-baseline justify-between gap-3">
                  <span className="text-muted-foreground">{formatDay(order.created_at)}</span>
                  <span className="min-w-0 flex-1 truncate">{order.status.replaceAll("_", " ")}</span>
                  <span className="tabular-nums">{formatPrice(order.total_cents)}</span>
                </li>
              ))}
            </ul>
          </div>
        )}
      </div>
    </Section>
  );
}

function Payment({ review }: { review: Review }) {
  const card = review.card;
  return (
    <Section title="Payment">
      <dl className="flex flex-col gap-2 rounded-xl border bg-card p-5 text-sm">
        <Row
          label="Card"
          value={
            card
              ? [cardBrand(card.brand), card.funding, card.country && `from ${card.country}`]
                  .filter(Boolean)
                  .join(" · ")
              : "None: gift cards paid it all"
          }
        />
        <Row label="IP address" value={review.ip ?? "Unknown"} />
      </dl>
    </Section>
  );
}

function Decided({ review }: { review: Review }) {
  return (
    <Section title="Decision">
      <div className="flex flex-col gap-2 rounded-xl border bg-card p-5 text-sm">
        <p className="font-medium">{review.decision === "approve" ? "Approved" : "Rejected"}</p>
        <p className="text-muted-foreground">
          {review.note ?? "Nobody decided in time, so the store rejected it at the deadline."}
        </p>
        <p className="text-muted-foreground">{outcome(review)}</p>
        {review.blocks.length > 0 && (
          <div className="mt-1 flex flex-wrap items-center gap-1.5 border-t pt-3">
            <span className="mr-0.5 text-muted-foreground">Blocked:</span>
            {review.blocks.map((block) => (
              <span
                key={block.id}
                className={
                  block.removed_at
                    ? "rounded-md bg-muted px-1.5 py-0.5 text-xs text-muted-foreground line-through"
                    : "rounded-md bg-destructive/10 px-1.5 py-0.5 text-xs font-medium text-destructive"
                }
                title={block.removed_at ? `Removed ${formatMoment(block.removed_at)}` : undefined}
              >
                {blockKindName(block.kind)}
              </span>
            ))}
            <Link
              href="/admin/blocklist"
              className="ml-auto text-xs text-muted-foreground underline underline-offset-4 hover:text-foreground"
            >
              Blocklist
            </Link>
          </div>
        )}
      </div>
    </Section>
  );
}

// Why each box is or isn't ticked to begin with: card and account point at the fraudster; a
// device or an address is often shared, so blocking one can stop innocent people (ADR-0031).
const BLOCK_HINTS: Record<BlockKind, string> = {
  card: "Refused next time, on any account.",
  device: "Often shared by a household.",
  user: "This customer can't check out again.",
  address: "Often shared: families, dorms, forwarders.",
};
const NOTHING_TO_BLOCK: Partial<Record<BlockKind, string>> = {
  card: "No card: gift cards paid it all.",
  address: "Nothing ships to an address.",
};
const TICKED: readonly BlockKind[] = ["card", "user"];

function DecideForm({
  orderId,
  blockable,
  onDecided,
}: {
  orderId: string;
  blockable: BlockKind[];
  onDecided: (notice: string | null) => void;
}) {
  const noteId = useId();
  const [note, setNote] = useState("");
  const [block, setBlock] = useState<BlockKind[]>(() => blockable.filter((kind) => TICKED.includes(kind)));
  const [deciding, setDeciding] = useState<Decision | null>(null);
  const [error, setError] = useState<string | null>(null);

  async function decide(decision: Decision) {
    if (note.trim() === "") {
      setError("Write a note first: why, for whoever reads the audit log later.");
      return;
    }
    setDeciding(decision);
    setError(null);
    try {
      const { data, error: refused, response } = await api.POST("/api/admin/reviews/{order_id}/decision", {
        params: { path: { order_id: orderId } },
        body: { decision, note, block: decision === "reject" ? block : [] },
      });
      if (data) {
        onDecided(null); // the page loads the review again and shows the decision
      } else if (response.status === 409 && refused?.error.code === "nothing_to_block") {
        setError("This order has nothing to block for one of the boxes ticked. Untick it and try again.");
      } else if (response.status === 409) {
        onDecided("Someone else decided this review first. This is what they decided.");
      } else if (response.status === 503) {
        setError("Stripe isn't answering, so nothing changed. Try again in a minute.");
      } else {
        setError("That didn't work, and nothing changed. Try again in a moment.");
      }
    } catch {
      setError("We couldn't reach the store, and nothing changed. Try again in a moment.");
    } finally {
      setDeciding(null);
    }
  }

  return (
    <Section title="Decide">
      <form className="flex flex-col gap-4 rounded-xl border bg-card p-5" onSubmit={(event) => event.preventDefault()}>
        <div className="flex flex-col gap-2">
          <Label htmlFor={noteId}>Note</Label>
          <Textarea
            id={noteId}
            value={note}
            maxLength={500}
            placeholder="Called the customer, the address matches their last order…"
            aria-invalid={error !== null && note.trim() === ""}
            onChange={(event) => setNote(event.target.value)}
          />
          <p className="text-xs text-muted-foreground">Kept in the audit log with your decision.</p>
        </div>
        <fieldset className="flex flex-col gap-3" disabled={deciding !== null}>
          <legend className="mb-3 text-sm font-medium">If rejected, also block</legend>
          {BLOCK_KINDS.map((kind) => {
            const there = blockable.includes(kind);
            return (
              <label key={kind} className={there ? "flex items-start gap-3" : "flex items-start gap-3 opacity-50"}>
                <input
                  type="checkbox"
                  className="mt-0.5 size-4 shrink-0 accent-primary"
                  checked={block.includes(kind)}
                  disabled={!there}
                  onChange={(event) =>
                    setBlock((current) =>
                      event.target.checked ? [...current, kind] : current.filter((k) => k !== kind),
                    )
                  }
                />
                <span className="flex flex-col gap-0.5">
                  <span className="text-sm leading-none font-medium">{blockKindName(kind)}</span>
                  <span className="text-xs text-muted-foreground">
                    {there ? BLOCK_HINTS[kind] : NOTHING_TO_BLOCK[kind]}
                  </span>
                </span>
              </label>
            );
          })}
        </fieldset>
        {error && (
          <p role="alert" className="text-sm text-destructive">
            {error}
          </p>
        )}
        <div className="grid grid-cols-2 gap-3">
          <Button type="button" disabled={deciding !== null} onClick={() => decide("approve")}>
            {deciding === "approve" ? "Approving…" : "Approve"}
          </Button>
          <Button
            type="button"
            variant="destructive"
            disabled={deciding !== null}
            onClick={() => decide("reject")}
          >
            {deciding === "reject" ? "Rejecting…" : "Reject"}
          </Button>
        </div>
        <p className="text-xs text-muted-foreground">
          Approve takes the held money and ships it. Reject releases the hold, cancels it, blocks what&apos;s ticked, and tells the customer we couldn&apos;t confirm it, never why.
        </p>
      </form>
    </Section>
  );
}

export function DetailSkeleton() {
  return (
    <div className="flex flex-col gap-8" aria-hidden>
      <div className="h-10 w-64 animate-pulse rounded-md bg-muted" />
      <div className="grid gap-8 lg:grid-cols-[minmax(0,1fr)_22rem]">
        <div className="h-72 animate-pulse rounded-xl bg-muted" />
        <div className="h-72 animate-pulse rounded-xl bg-muted" />
      </div>
    </div>
  );
}
