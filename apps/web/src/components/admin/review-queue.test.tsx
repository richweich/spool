import { screen, within } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { type QueuedReview, ReviewQueue } from "@/components/admin/review-queue";
import { apiError, fakeStoreApi, json } from "@/test/fake-store-api";
import { renderPage } from "@/test/render";

const NOW = new Date("2027-01-08T15:00:00Z");
const ADMIN = { id: "a0000000-0000-4000-8000-000000000001", email: "admin@example.com", role: "admin" };

const FLOWERS: QueuedReview = {
  order_id: "f1000000-0000-4000-8000-000000000001",
  customer_email: "priya@example.com",
  opened_at: "2027-01-08T14:00:00Z",
  decide_by: "2027-01-14T14:00:00Z",
  due_at: "2027-01-09T00:00:00Z", // the florist needs it confirmed: 9 hours from NOW
  flowers_on: "2027-01-10",
  total_cents: 43800,
  card_amount_cents: 43800,
  gift_cards_cents: 0,
  countries: ["DE"],
  rules_fired: ["brand_new_account_big_order"],
  fallback_used: false,
};
const GIFT_CARDS: QueuedReview = {
  ...FLOWERS,
  order_id: "a2000000-0000-4000-8000-000000000002",
  customer_email: "lee@example.com",
  due_at: "2027-01-14T14:00:00Z",
  flowers_on: null,
  total_cents: 40100,
  gift_cards_cents: 20000,
  countries: ["PH"],
  rules_fired: [],
  fallback_used: true,
};

function serve(reviews: () => Response) {
  return fakeStoreApi({
    "GET /api/auth/session": () => json({ user: ADMIN }),
    "GET /api/admin/reviews": reviews,
  });
}

describe("ReviewQueue", () => {
  beforeEach(() => vi.useFakeTimers({ now: NOW, toFake: ["Date"] }));
  afterEach(() => vi.useRealTimers());

  it("lists the reviews in the API's order, each a link to its page", async () => {
    serve(() => json([FLOWERS, GIFT_CARDS]));
    renderPage(<ReviewQueue />);

    const rows = await screen.findAllByRole("link", { name: /Due/ });
    expect(rows.map((row) => row.getAttribute("href"))).toEqual([
      `/admin/reviews/${FLOWERS.order_id}`,
      `/admin/reviews/${GIFT_CARDS.order_id}`,
    ]);
    const [flowers, giftCards] = rows.map((row) => within(row)) as [
      ReturnType<typeof within>,
      ReturnType<typeof within>,
    ];
    expect(flowers.getByText("Due in 9 hours").className).toContain("text-destructive");
    expect(flowers.getByText("Brand new account big order")).toBeTruthy();
    expect(flowers.getByText("Flowers Sun, Jan 10")).toBeTruthy();
    expect(giftCards.getByText("Due in 6 days").className).not.toContain("text-destructive");
    expect(giftCards.getByText("PayGuard didn't answer")).toBeTruthy();
    expect(giftCards.getByText("$200 in gift cards")).toBeTruthy();
    expect(giftCards.getByText("to PH")).toBeTruthy();
  });

  it("says when there is nothing to review", async () => {
    serve(() => json([]));
    renderPage(<ReviewQueue />);
    expect(await screen.findByText(/Nothing to review/)).toBeTruthy();
  });

  it("sends someone signed out to log in, and back here after", async () => {
    serve(() => apiError(401, "not_authenticated", "Log in first."));
    renderPage(<ReviewQueue />);
    const login = await screen.findByRole("link", { name: "Log in" });
    expect(login.getAttribute("href")).toBe("/login?next=%2Fadmin%2Freviews");
    expect(screen.getByRole("alert").textContent).toMatch(/admin account/);
  });

  it("tells a customer the page isn't for them", async () => {
    serve(() => apiError(403, "forbidden", "Admins only."));
    renderPage(<ReviewQueue />);
    expect((await screen.findByRole("alert")).textContent).toBe("This page is for Spool's admins.");
  });
});
