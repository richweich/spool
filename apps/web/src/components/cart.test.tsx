import { screen, within } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";

import { AddToCart } from "@/components/add-to-cart";
import type { Cart, CartLine } from "@/components/cart-provider";
import { CartView } from "@/components/cart-view";
import { apiError, fakeStoreApi, json } from "@/test/fake-store-api";
import { renderPage, router } from "@/test/render";

vi.mock("next/navigation", () => ({ useRouter: () => router }));

const LAMPS = {
  id: "0b6a7c1e-1d2f-4a3b-9c4d-5e6f7a8b9c0d",
  slug: "lumen-lamps",
  title: "Lumen lamps",
  category: "distance-lamps" as const,
  price_cents: 17900,
  is_pair: true,
  personalization: "none" as const,
  image: "/catalog/distance-lamps.svg",
};
const MUG = { ...LAMPS, id: "1c7b8d2f-2e3a-4b4c-8d5e-6f7a8b9c0d1e", slug: "mug", title: "Mug", price_cents: 1500, is_pair: false };

function line(product: typeof LAMPS, quantity: number, available = true): CartLine {
  return {
    id: `line-${product.slug}`,
    product,
    quantity,
    line_total_cents: quantity * product.price_cents,
    available,
  };
}

function cartOf(...lines: CartLine[]): Cart {
  const counted = lines.filter((l) => l.available);
  return {
    lines,
    item_count: counted.reduce((n, l) => n + l.quantity, 0),
    subtotal_cents: counted.reduce((n, l) => n + l.line_total_cents, 0),
  };
}

const EMPTY = cartOf();
const header = () => within(screen.getByRole("banner"));
const visitor = { "GET /api/auth/session": () => json({ user: null }) };

describe("cart badge", () => {
  it("shows how many items are in the cart", async () => {
    fakeStoreApi({ ...visitor, "GET /api/cart": () => json(cartOf(line(LAMPS, 2), line(MUG, 1))) });
    renderPage();
    const badge = await header().findByRole("link", { name: "Cart, 3 items" });
    expect(badge.getAttribute("href")).toBe("/cart");
  });
});

describe("AddToCart", () => {
  it("adds the product and the badge follows without another request", async () => {
    const server = fakeStoreApi({
      ...visitor,
      "GET /api/cart": () => json(EMPTY),
      "POST /api/cart/items": () => json(cartOf(line(LAMPS, 1))),
    });
    const { user } = renderPage(<AddToCart productId={LAMPS.id} />);
    await header().findByRole("link", { name: "Cart, 0 items" });

    await user.click(screen.getByRole("button", { name: "Add to cart" }));

    expect(await screen.findByText("Added to your cart.")).toBeTruthy();
    expect(header().getByRole("link", { name: "Cart, 1 item" })).toBeTruthy();
    const [add] = server.to("/api/cart/items");
    expect(await add?.json()).toEqual({ product_id: LAMPS.id, quantity: 1 });
    expect(server.to("/api/cart")).toHaveLength(1);
  });

  it("shows the store's message when the add is refused", async () => {
    fakeStoreApi({
      ...visitor,
      "GET /api/cart": () => json(EMPTY),
      "POST /api/cart/items": () =>
        apiError(409, "quantity_limit", "You can have at most 10 of one item in your cart."),
    });
    const { user } = renderPage(<AddToCart productId={LAMPS.id} />);
    await user.click(screen.getByRole("button", { name: "Add to cart" }));
    expect(await screen.findByText("You can have at most 10 of one item in your cart.")).toBeTruthy();
    expect(screen.getByRole("button", { name: "Add to cart" }).hasAttribute("disabled")).toBe(false);
  });
});

describe("CartView", () => {
  it("lists the lines with their totals and the subtotal", async () => {
    fakeStoreApi({ ...visitor, "GET /api/cart": () => json(cartOf(line(LAMPS, 2), line(MUG, 1))) });
    renderPage(<CartView />);
    expect(await screen.findByRole("link", { name: "Lumen lamps" })).toBeTruthy();
    expect(screen.getByText("$358")).toBeTruthy(); // 2 x $179
    const summary = within(screen.getByRole("complementary", { name: "Summary" }));
    expect(summary.getByText("Subtotal (3 items)")).toBeTruthy();
    expect(summary.getByText("$373")).toBeTruthy();
  });

  it("changes a quantity through the API and shows the answer", async () => {
    const server = fakeStoreApi({
      ...visitor,
      "GET /api/cart": () => json(cartOf(line(LAMPS, 1))),
      "PATCH /api/cart/items/line-lumen-lamps": () => json(cartOf(line(LAMPS, 2))),
    });
    const { user } = renderPage(<CartView />);
    const fewer = await screen.findByRole("button", { name: "One fewer Lumen lamps" });
    expect(fewer.hasAttribute("disabled")).toBe(true); // Remove is the way to zero

    await user.click(screen.getByRole("button", { name: "One more Lumen lamps" }));

    expect(await header().findByRole("link", { name: "Cart, 2 items" })).toBeTruthy();
    const [patch] = server.to("/api/cart/items/line-lumen-lamps");
    expect(await patch?.json()).toEqual({ quantity: 2 });
  });

  it("stops at the quantity limit", async () => {
    fakeStoreApi({ ...visitor, "GET /api/cart": () => json(cartOf(line(LAMPS, 10))) });
    renderPage(<CartView />);
    const more = await screen.findByRole("button", { name: "One more Lumen lamps" });
    expect(more.hasAttribute("disabled")).toBe(true);
  });

  it("removes a line and shows the empty cart", async () => {
    const server = fakeStoreApi({
      ...visitor,
      "GET /api/cart": () => json(cartOf(line(LAMPS, 1))),
      "DELETE /api/cart/items/line-lumen-lamps": () => json(EMPTY),
    });
    const { user } = renderPage(<CartView />);
    await user.click(await screen.findByRole("button", { name: "Remove Lumen lamps" }));

    expect(await screen.findByText("Your cart is empty.")).toBeTruthy();
    expect(screen.getByRole("link", { name: "Browse gifts" }).getAttribute("href")).toBe("/");
    expect(server.to("/api/cart/items/line-lumen-lamps")).toHaveLength(1);
  });

  it("reloads the cart when a line is already gone", async () => {
    let cart = cartOf(line(LAMPS, 1), line(MUG, 1));
    const server = fakeStoreApi({
      ...visitor,
      "GET /api/cart": () => json(cart),
      "PATCH /api/cart/items/line-mug": () => {
        cart = cartOf(line(LAMPS, 1)); // removed in another tab meanwhile
        return apiError(404, "cart_item_not_found", "That item is no longer in your cart.");
      },
    });
    const { user } = renderPage(<CartView />);
    await user.click(await screen.findByRole("button", { name: "One more Mug" }));

    await vi.waitFor(() => expect(screen.queryByRole("link", { name: "Mug" })).toBeNull());
    expect(server.to("/api/cart")).toHaveLength(2);
  });

  it("shows a product that is no longer sold, without counting it", async () => {
    fakeStoreApi({
      ...visitor,
      "GET /api/cart": () => json(cartOf(line(LAMPS, 1), line(MUG, 2, false))),
    });
    renderPage(<CartView />);
    expect(await screen.findByText("No longer available")).toBeTruthy();
    expect(screen.queryByRole("button", { name: "One more Mug" })).toBeNull();
    expect(screen.getByRole("button", { name: "Remove Mug" })).toBeTruthy();
    expect(screen.getByText("Subtotal (1 item)")).toBeTruthy();
  });

  it("says so when the cart can't be loaded", async () => {
    fakeStoreApi({
      ...visitor,
      "GET /api/cart": () => Promise.reject(new TypeError("Failed to fetch")),
    });
    renderPage(<CartView />);
    expect(await screen.findByRole("alert")).toBeTruthy();
  });
});
