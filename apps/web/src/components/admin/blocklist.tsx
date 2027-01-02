"use client";

import Link from "next/link";
import { useEffect, useId, useState } from "react";

import { AdminGate } from "@/components/admin/admin-gate";
import { blockKindName, cardBrand, formatMoment } from "@/components/admin/format";
import { orderNumber } from "@/components/admin/review-detail";
import { Button } from "@/components/ui/button";
import { Label } from "@/components/ui/label";
import { Textarea } from "@/components/ui/textarea";
import { api } from "@/lib/api/client";
import type { components } from "@/lib/api/schema";

export type BlockedEntry = components["schemas"]["BlockedEntry"];

type State =
  | { status: "loading" }
  | { status: "denied"; code: 401 | 403 }
  | { status: "error" }
  | { status: "loaded"; entries: BlockedEntry[] };

/** What the hash stands for, in words a person tells entries apart by. */
export function describe(entry: BlockedEntry): string {
  switch (entry.kind) {
    case "card": {
      const card = entry.card;
      if (!card) return "A card";
      return [cardBrand(card.brand), card.funding, card.country && `from ${card.country}`]
        .filter(Boolean)
        .join(" · ");
    }
    case "address":
      return entry.place ?? "An address";
    case "device":
      return entry.browser && entry.browser !== "Other" ? `A ${entry.browser} browser` : "A device";
    case "user":
      return entry.customer_email;
  }
}

/** Everything PayGuard blocks now (ADR-0031): where each entry came from, and a way to take it off. */
export function Blocklist() {
  const [state, setState] = useState<State>({ status: "loading" });
  const [notice, setNotice] = useState<string | null>(null);
  const [version, setVersion] = useState(0); // bumped after a removal: load the list again

  useEffect(() => {
    const controller = new AbortController();
    api
      .GET("/api/admin/blocklist", { signal: controller.signal })
      .then(({ data, response }) => {
        if (response.status === 401 || response.status === 403) {
          setState({ status: "denied", code: response.status });
        } else {
          setState(data ? { status: "loaded", entries: data } : { status: "error" });
        }
      })
      .catch(() => {
        if (!controller.signal.aborted) setState({ status: "error" });
      });
    return () => controller.abort();
  }, [version]);

  if (state.status === "loading") return <BlocklistSkeleton />;
  if (state.status === "denied") return <AdminGate status={state.code} next="/admin/blocklist" />;
  if (state.status === "error") {
    return (
      <p role="alert" className="text-muted-foreground">
        We couldn&apos;t load the blocklist. Please try again in a moment.
      </p>
    );
  }

  function removed(message: string) {
    setNotice(message);
    setVersion((current) => current + 1);
  }

  return (
    <div className="flex flex-col gap-4">
      {notice && (
        <p role="status" className="rounded-lg border bg-muted/50 p-3 text-sm">
          {notice}
        </p>
      )}
      {state.entries.length === 0 ? (
        <p className="text-muted-foreground">
          Nothing is blocked. A reviewer adds to the blocklist when rejecting an order.
        </p>
      ) : (
        <>
          <p className="text-sm text-muted-foreground">
            {`${state.entries.length} blocked. PayGuard refuses these at checkout, whatever else it sees.`}
          </p>
          <ul className="flex flex-col divide-y rounded-xl border">
            {state.entries.map((entry) => (
              <Entry key={entry.id} entry={entry} onRemoved={removed} />
            ))}
          </ul>
        </>
      )}
    </div>
  );
}

function Entry({ entry, onRemoved }: { entry: BlockedEntry; onRemoved: (notice: string) => void }) {
  const [removing, setRemoving] = useState(false);
  return (
    <li className="flex flex-col gap-3 p-4">
      <div className="grid grid-cols-[minmax(0,1fr)_auto] items-start gap-x-4 gap-y-1">
        <div className="flex min-w-0 flex-col gap-1">
          <span className="flex min-w-0 items-baseline gap-2">
            <span className="shrink-0 rounded-md bg-destructive/10 px-1.5 py-0.5 text-xs font-medium text-destructive">
              {blockKindName(entry.kind)}
            </span>
            <span className="min-w-0 text-sm font-medium [overflow-wrap:anywhere]">{describe(entry)}</span>
          </span>
          <span className="flex flex-col text-xs text-muted-foreground [overflow-wrap:anywhere]">
            <span>
              {"From order "}
              <Link
                href={`/admin/reviews/${entry.order_id}`}
                className="font-mono underline underline-offset-4 hover:text-foreground"
              >
                {orderNumber(entry.order_id)}
              </Link>
              {entry.kind !== "user" && ` by ${entry.customer_email}`}
            </span>
            <span>{`Blocked by ${entry.added_by} on ${formatMoment(entry.added_at)}`}</span>
          </span>
          <span className="text-sm text-muted-foreground">{`“${entry.note}”`}</span>
        </div>
        {!removing && (
          <Button variant="outline" size="sm" onClick={() => setRemoving(true)}>
            Remove
          </Button>
        )}
      </div>
      {removing && (
        <RemoveForm entry={entry} onCancel={() => setRemoving(false)} onRemoved={onRemoved} />
      )}
    </li>
  );
}

function RemoveForm({
  entry,
  onCancel,
  onRemoved,
}: {
  entry: BlockedEntry;
  onCancel: () => void;
  onRemoved: (notice: string) => void;
}) {
  const noteId = useId();
  const [note, setNote] = useState("");
  const [sending, setSending] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const what = `${blockKindName(entry.kind)} ${describe(entry)}`;

  async function remove() {
    if (note.trim() === "") {
      setError("Write a note first: why, for whoever reads the audit log later.");
      return;
    }
    setSending(true);
    setError(null);
    try {
      const { response } = await api.POST("/api/admin/blocklist/{entry_id}/removal", {
        params: { path: { entry_id: entry.id } },
        body: { note },
      });
      if (response.ok) {
        onRemoved(`Removed: ${what}. PayGuard lets it through again within seconds.`);
      } else if (response.status === 409 || response.status === 404) {
        onRemoved(`Someone removed ${what} already.`);
      } else {
        setError("That didn't work, and nothing changed. Try again in a moment.");
      }
    } catch {
      setError("We couldn't reach the store, and nothing changed. Try again in a moment.");
    } finally {
      setSending(false);
    }
  }

  return (
    <form
      className="flex flex-col gap-3 rounded-lg border bg-muted/30 p-4"
      onSubmit={(event) => {
        event.preventDefault();
        void remove();
      }}
    >
      <div className="flex flex-col gap-2">
        <Label htmlFor={noteId}>Why remove it?</Label>
        <Textarea
          id={noteId}
          value={note}
          maxLength={500}
          placeholder="The customer called: the device is a shared family laptop…"
          aria-invalid={error !== null && note.trim() === ""}
          onChange={(event) => setNote(event.target.value)}
        />
      </div>
      {error && (
        <p role="alert" className="text-sm text-destructive">
          {error}
        </p>
      )}
      <div className="flex justify-end gap-2">
        <Button type="button" variant="ghost" size="sm" onClick={onCancel} disabled={sending}>
          Cancel
        </Button>
        <Button type="submit" variant="destructive" size="sm" disabled={sending}>
          {sending ? "Removing…" : "Remove from blocklist"}
        </Button>
      </div>
    </form>
  );
}

function BlocklistSkeleton() {
  return (
    <ul className="flex flex-col divide-y rounded-xl border" aria-hidden>
      {[0, 1, 2].map((row) => (
        <li key={row} className="flex items-center gap-4 p-4">
          <div className="h-12 flex-1 animate-pulse rounded-md bg-muted" />
          <div className="h-8 w-20 animate-pulse rounded-md bg-muted" />
        </li>
      ))}
    </ul>
  );
}
