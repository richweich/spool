import { screen, within } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { type Review, ReviewDetail } from "@/components/admin/review-detail";
import { apiError, fakeStoreApi, json } from "@/test/fake-store-api";
import { renderPage } from "@/test/render";

const NOW = new Date("2027-01-08T15:00:00Z");
const ADMIN = { id: "a0000000-0000-4000-8000-000000000001", email: "admin@example.com", role: "admin" };
const ORDER = "afd63024-5444-4961-b358-7c521bea0260";
const URL = `/api/admin/reviews/${ORDER}`;

const OPEN: Review = {
  order_id: ORDER,
  order_status: "in_review",
  placed_at: "2027-01-08T14:00:00Z",
  ip: "203.0.113.7",
  opened_at: "2027-01-08T14:00:00Z",
  decide_by: "2027-01-14T14:00:00Z",
  due_at: "2027-01-14T14:00:00Z",
  decision: null,
  decided_at: null,
  decided_by: null,
  note: null,
  subtotal_cents: 37900,
  discount_cents: 0,
  shipping_cents: 2200,
  gift_card_cents: 0,
  card_amount_cents: 40100,
  total_cents: 40100,
  items: [
    { title: "$200 e-gift card", quantity: 1, unit_price_cents: 20000 },
    { title: "Lumen lamps", quantity: 1, unit_price_cents: 17900 },
  ],
  shipments: [
    {
      kind: "parcel",
      status: "on_hold",
      recipient_name: "Sam Rivera",
      city: "Quezon City",
      region: "Metro Manila",
      country: "PH",
      delivery_date: null,
      other_accounts_here: 3,
    },
  ],
  gift_cards: [{ initial_cents: 20000, recipient_email: "friend@example.com" }],
  card: { brand: "visa", country: "US", funding: "credit" },
  risk: {
    decision: "review",
    score: null,
    reasons: [{ rule: "shared_card", detail: "This card was used by 3 accounts in the last 24 hours" }],
    model_version: "rules/1",
    fallback_used: false,
    fallback_reason: null,
  },
  customer: {
    email: "lee@example.com",
    signed_up_at: "2027-01-08T11:00:00Z",
    other_orders: [],
  },
  blockable: ["card", "device", "user", "address"],
  blocks: [],
};
const APPROVED: Review = {
  ...OPEN,
  order_status: "paid",
  decision: "approve",
  decided_at: "2027-01-08T15:00:00Z",
  decided_by: ADMIN.email,
  note: "Called them",
};

function serve(review: () => Response, decision?: () => Response) {
  return fakeStoreApi({
    "GET /api/auth/session": () => json({ user: ADMIN }),
    "GET /api/auth/csrf": () => json({ csrf_token: "token" }),
    [`GET ${URL}`]: review,
    ...(decision && { [`POST ${URL}/decision`]: decision }),
  });
}

describe("ReviewDetail", () => {
  beforeEach(() => vi.useFakeTimers({ now: NOW, toFake: ["Date"] }));
  afterEach(() => vi.useRealTimers());

  it("shows what an admin decides on", async () => {
    serve(() => json(OPEN));
    renderPage(<ReviewDetail orderId={ORDER} />);

    expect(await screen.findByRole("heading", { name: "Order afd63024" })).toBeTruthy();
    expect(screen.getByText(/Decide by Jan 14, 2:00 PM UTC \(in 6 days\)\. After that the store rejects it itself\./)).toBeTruthy();
    const why = within(screen.getByRole("region", { name: "Why it's held" }));
    expect(why.getByText("Shared card")).toBeTruthy();
    expect(screen.getByText("3 other accounts have had orders sent to this address.")).toBeTruthy();
    expect(screen.getByText("To friend@example.com")).toBeTruthy();
    expect(screen.getByText("On the card, held")).toBeTruthy();
    expect(screen.getByText("Signed up 3 hours before this order")).toBeTruthy();
    expect(screen.getByText("Visa · credit · from US")).toBeTruthy();
  });

  it("asks for a note before deciding, and sends nothing without one", async () => {
    const server = serve(() => json(OPEN), () => json({}));
    const { user } = renderPage(<ReviewDetail orderId={ORDER} />);
    await user.click(await screen.findByRole("button", { name: "Approve" }));

    expect(screen.getByRole("alert").textContent).toMatch(/Write a note first/);
    expect(server.to(`${URL}/decision`)).toEqual([]);
  });

  it("approves, then shows the decision as the store has it", async () => {
    const server = serve(
      () => json(OPEN),
      () => json({ order_id: ORDER, decision: "approve", order_status: "paid", blocked: [] }),
    );
    const { user } = renderPage(<ReviewDetail orderId={ORDER} />);
    await user.type(await screen.findByLabelText("Note"), "Called them");
    server.routes[`GET ${URL}`] = () => json(APPROVED);
    await user.click(screen.getByRole("button", { name: "Approve" }));

    const decision = within(await screen.findByRole("region", { name: "Decision" }));
    expect(decision.getByText("Approved")).toBeTruthy();
    expect(decision.getByText("Called them")).toBeTruthy();
    expect(decision.getByText("The order is paid: it ships and its e-gift cards go out.")).toBeTruthy();
    expect(await server.to(`${URL}/decision`)[0]?.json()).toEqual({
      decision: "approve",
      note: "Called them",
      block: [], // whatever is ticked: only a reject blocks
    });
    expect(screen.queryByRole("button", { name: "Approve" })).toBeNull();
    expect(screen.getByText("On the card")).toBeTruthy();
  });

  it("rejects, blocking the card and the account unless the reviewer says otherwise", async () => {
    const server = serve(
      () => json(OPEN),
      () => json({ order_id: ORDER, decision: "reject", order_status: "canceled", blocked: [] }),
    );
    const { user } = renderPage(<ReviewDetail orderId={ORDER} />);
    const blocking = within(await screen.findByRole("group", { name: "If rejected, also block" }));
    const box = (name: string) => blocking.getByRole("checkbox", { name: new RegExp(`^${name}`) });
    expect([box("Card"), box("Device"), box("Account"), box("Address")].map((b) => (b as HTMLInputElement).checked))
      .toEqual([true, false, true, false]);
    expect(blocking.getByText("Often shared by a household.")).toBeTruthy();

    await user.click(box("Device"));
    await user.click(box("Card"));
    await user.type(screen.getByLabelText("Note"), "Stolen card");
    server.routes[`GET ${URL}`] = () =>
      json({
        ...OPEN,
        order_status: "canceled",
        decision: "reject",
        decided_at: NOW.toISOString(),
        decided_by: ADMIN.email,
        note: "Stolen card",
        blocks: [
          { id: "b1", kind: "device", removed_at: null },
          { id: "b2", kind: "user", removed_at: "2027-01-08T15:30:00Z" },
        ],
      });
    await user.click(screen.getByRole("button", { name: "Reject" }));

    const decision = within(await screen.findByRole("region", { name: "Decision" }));
    expect(await server.to(`${URL}/decision`)[0]?.json()).toEqual({
      decision: "reject",
      note: "Stolen card",
      block: ["user", "device"],
    });
    expect(decision.getByText("Blocked:")).toBeTruthy();
    expect(decision.getByText("Device")).toBeTruthy();
    expect(decision.getByText("Account").getAttribute("title")).toBe("Removed Jan 8, 3:30 PM UTC");
    expect(decision.getByRole("link", { name: "Blocklist" }).getAttribute("href")).toBe("/admin/blocklist");
  });

  it("can't block a card or an address the order doesn't have", async () => {
    serve(() => json({ ...OPEN, blockable: ["device", "user"] }));
    renderPage(<ReviewDetail orderId={ORDER} />);
    const blocking = within(await screen.findByRole("group", { name: "If rejected, also block" }));
    const card = blocking.getByRole("checkbox", { name: /^Card/ }) as HTMLInputElement;
    expect([card.checked, card.disabled]).toEqual([false, true]);
    expect(blocking.getByText("No card: gift cards paid it all.")).toBeTruthy();
    expect(blocking.getByText("Nothing ships to an address.")).toBeTruthy();
    expect((blocking.getByRole("checkbox", { name: /^Account/ }) as HTMLInputElement).checked).toBe(true);
  });

  it("shows another admin's decision when they were first", async () => {
    const server = serve(
      () => json(OPEN),
      () => apiError(409, "not_in_review", "This order isn't waiting for a review."),
    );
    const { user } = renderPage(<ReviewDetail orderId={ORDER} />);
    await user.type(await screen.findByLabelText("Note"), "Looks fine");
    server.routes[`GET ${URL}`] = () => json({ ...APPROVED, decided_by: "sam@example.com" });
    await user.click(screen.getByRole("button", { name: "Reject" }));

    expect(await screen.findByText(/Someone else decided this review first/)).toBeTruthy();
    expect(screen.getByText(/Approved by sam@example.com/)).toBeTruthy();
  });

  it("says nothing changed when Stripe doesn't answer", async () => {
    serve(
      () => json(OPEN),
      () => apiError(503, "payment_unavailable", "Payments are unavailable."),
    );
    const { user } = renderPage(<ReviewDetail orderId={ORDER} />);
    await user.type(await screen.findByLabelText("Note"), "Called them");
    await user.click(screen.getByRole("button", { name: "Approve" }));

    expect((await screen.findByRole("alert")).textContent).toMatch(/Stripe isn't answering, so nothing changed/);
    expect(screen.getByRole("button", { name: "Approve" })).toBeTruthy();
  });

  it("says when the store rejected it at the deadline", async () => {
    serve(() =>
      json({ ...OPEN, order_status: "canceled", decision: "reject", decided_at: OPEN.decide_by }),
    );
    renderPage(<ReviewDetail orderId={ORDER} />);
    expect(await screen.findByText(/Rejected by the store, at the deadline/)).toBeTruthy();
    expect(screen.getByText(/Nobody decided in time/)).toBeTruthy();
  });

  it("says there's no review for an order that was never held", async () => {
    serve(() => apiError(404, "review_not_found", "There's no review for this order."));
    renderPage(<ReviewDetail orderId={ORDER} />);
    expect((await screen.findByRole("alert")).textContent).toBe("There's no review for this order.");
  });
});
