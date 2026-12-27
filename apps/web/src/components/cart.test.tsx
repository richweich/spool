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
  fulfillment: "ship" as const,
};
const MUG = { ...LAMPS, id: "1c7b8d2f-2e3a-4b4c-8d5e-6f7a8b9c0d1e", slug: "mug", title: "Mug", price_cents: 1500, is_pair: false };

function line(product: typeof LAMPS, quantity: number, available = true): CartLine {
  return {
    id: `line-${product.slug}`,
    product,
    engraving: null,
    quantity,
    line_total_cents: quantity * product.price_cents,
    available,
  };
}

function cartOf(...lines: CartLine[]): Cart {
  const counted = lines.filter((l) => l.available);
  const subtotal = counted.reduce((n, l) => n + l.line_total_cents, 0);
  return {
    lines,
    item_count: counted.reduce((n, l) => n + l.quantity, 0),
    subtotal_cents: subtotal,
    promo: null,
    discount_cents: 0,
    items_total_cents: subtotal,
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
  it("sends the engraving, and shows why one is refused", async () => {
    const reason = "We can engrave letters, numbers and punctuation, not emoji or symbols.";
    let refuse = true;
    const server = fakeStoreApi({
      ...visitor,
      "GET /api/cart": () => json(EMPTY),
      "POST /api/cart/items": () =>
        refuse ? apiError(400, "engraving_invalid", reason) : json(cartOf(line(LAMPS, 1))),
    });
    const { user } = renderPage(<AddToCart productId={LAMPS.id} engravable isPair />);
    const field = screen.getByLabelText("Engraving (optional)");
    expect(field.getAttribute("maxlength")).toBe("30");
    expect(screen.getByText(/Both pieces get the same text/)).toBeTruthy();

    await user.type(field, "Us $");
    await user.click(screen.getByRole("button", { name: "Add to cart" }));
    expect(await screen.findByText(reason)).toBeTruthy();
    expect(field.getAttribute("aria-invalid")).toBe("true");

    refuse = false;
    await user.clear(field);
    await user.type(field, "A & S{Enter}");
    expect(await screen.findByText(/Added to your cart/)).toBeTruthy();
    expect(await server.to("/api/cart/items")[1]?.json()).toEqual({
      product_id: LAMPS.id,
      quantity: 1,
      engraving: "A & S",
    });
  });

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
    expect(await add?.json()).toEqual({
      product_id: LAMPS.id,
      quantity: 1,
      engraving: null,
    });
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
    expect(summary.getAllByText("$373")).toHaveLength(2); // subtotal, and total with no code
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

  it("tells two engravings of one product apart", async () => {
    const berlin = { ...line(MUG, 1), id: "line-berlin", engraving: "Berlin" };
    const manila = { ...line(MUG, 1), id: "line-manila", engraving: "Manila" };
    const server = fakeStoreApi({
      ...visitor,
      "GET /api/cart": () => json(cartOf(berlin, manila)),
      "DELETE /api/cart/items/line-manila": () => json(cartOf(berlin)),
    });
    const { user } = renderPage(<CartView />);
    expect(await screen.findByText("Engraved: Berlin")).toBeTruthy();

    await user.click(screen.getByRole("button", { name: "Remove Mug engraved Manila" }));

    await vi.waitFor(() => expect(screen.queryByText("Engraved: Manila")).toBeNull());
    expect(server.to("/api/cart/items/line-manila")).toHaveLength(1);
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

  it("shows the fresh cart when a change finds the earlier order paid", async () => {
    // A lost payment answer: the order was charged after all, so the store closed this cart
    // instead of changing it (ADR-0017). The badge and page show the new, empty cart.
    let cart = cartOf(line(LAMPS, 1));
    const server = fakeStoreApi({
      ...visitor,
      "GET /api/cart": () => json(cart),
      "PATCH /api/cart/items/line-lumen-lamps": () => {
        cart = EMPTY;
        return apiError(409, "order_paid", "Your earlier payment went through.");
      },
    });
    const { user } = renderPage(<CartView />);
    await user.click(await screen.findByRole("button", { name: "One more Lumen lamps" }));

    expect(await screen.findByText("Your cart is empty.")).toBeTruthy();
    expect(screen.getByRole("status").textContent).toBe("Your earlier payment went through.");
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

describe("promo code", () => {
  const withPromo = (cart: Cart): Cart => ({
    ...cart,
    promo: { code: "MILES15", percent_off: 15 },
    discount_cents: 2685,
    items_total_cents: cart.subtotal_cents - 2685,
  });

  it("applies a code and shows the discount and the new total", async () => {
    const lamps = cartOf(line(LAMPS, 1));
    const server = fakeStoreApi({
      ...visitor,
      "GET /api/cart": () => json(lamps),
      "PUT /api/cart/promo": () => json(withPromo(lamps)),
    });
    const { user } = renderPage(<CartView />);
    await user.type(await screen.findByLabelText("Promo code"), "miles15");
    await user.click(screen.getByRole("button", { name: "Apply" }));

    const summary = within(screen.getByRole("complementary", { name: "Summary" }));
    expect(await summary.findByText("MILES15 (15% off)")).toBeTruthy();
    expect(summary.getByText("−$26.85")).toBeTruthy();
    expect(summary.getByText("$152.15")).toBeTruthy();
    expect(await server.to("/api/cart/promo")[0]?.json()).toEqual({ code: "miles15" });
  });

  it("shows the store's answer for a code that doesn't work", async () => {
    fakeStoreApi({
      ...visitor,
      "GET /api/cart": () => json(cartOf(line(LAMPS, 1))),
      "PUT /api/cart/promo": () => apiError(400, "promo_invalid", "That code isn't valid."),
    });
    const { user } = renderPage(<CartView />);
    const input = await screen.findByLabelText("Promo code");
    await user.type(input, "NOPE");
    await user.click(screen.getByRole("button", { name: "Apply" }));

    expect(await screen.findByText("That code isn't valid.")).toBeTruthy();
    expect(input.getAttribute("aria-invalid")).toBe("true");
    expect((input as HTMLInputElement).value).toBe("NOPE"); // kept, to fix a typo
  });

  it("removes an applied code", async () => {
    const lamps = cartOf(line(LAMPS, 1));
    fakeStoreApi({
      ...visitor,
      "GET /api/cart": () => json(withPromo(lamps)),
      "DELETE /api/cart/promo": () => json(lamps),
    });
    const { user } = renderPage(<CartView />);
    await user.click(await screen.findByRole("button", { name: "Remove code MILES15" }));
    expect(await screen.findByLabelText("Promo code")).toBeTruthy();
    expect(screen.queryByText("MILES15 (15% off)")).toBeNull();
  });
});
