import { screen, within } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";

import type { Cart } from "@/components/cart-provider";
import { type Address, CheckoutView } from "@/components/checkout-view";
import { apiError, fakeStoreApi, json } from "@/test/fake-store-api";
import { ALEX, renderPage, router } from "@/test/render";

vi.mock("next/navigation", () => ({ useRouter: () => router }));

const MUG = {
  id: "1c7b8d2f-2e3a-4b4c-8d5e-6f7a8b9c0d1e",
  slug: "mug",
  title: "Mug",
  category: "distance-lamps" as const,
  price_cents: 1500,
  is_pair: false,
  personalization: "none" as const,
  image: "/x.svg",
};
const CART: Cart = {
  lines: [{ id: "line-mug", product: MUG, quantity: 2, line_total_cents: 3000, available: true }],
  item_count: 2,
  subtotal_cents: 3000,
  promo: null,
  discount_cents: 0,
  items_total_cents: 3000,
};
const EMPTY: Cart = { ...CART, lines: [], item_count: 0, subtotal_cents: 0, items_total_cents: 0 };

const MANILA: Address = {
  id: "a1a1a1a1-0000-4000-8000-000000000001",
  name: "Sam Rivera",
  line1: "12 Rose St.",
  line2: null,
  city: "Quezon City",
  region: "Metro Manila",
  postal_code: "1100",
  country: "PH",
};
const BOSTON: Address = { ...MANILA, id: "b2b2b2b2-0000-4000-8000-000000000002", city: "Boston", region: "MA", country: "US" };
const COUNTRIES = [
  { code: "US", name: "United States", shipping_cents: 600 },
  { code: "PH", name: "Philippines", shipping_cents: 2200 },
];
const SHIPPING: Record<string, number> = { [MANILA.id]: 2200, [BOSTON.id]: 600 };

async function quoteFor(request: Request) {
  const { address_id } = (await request.clone().json()) as { address_id: string };
  const ship_to = [MANILA, BOSTON].find((a) => a.id === address_id)!;
  const shipping_cents = SHIPPING[address_id]!;
  return json({ cart: CART, ship_to, shipping_cents, total_cents: CART.items_total_cents + shipping_cents });
}

function signedIn(routes: Record<string, (request: Request) => Response | Promise<Response>>) {
  return fakeStoreApi({
    "GET /api/auth/session": () => json({ user: ALEX }),
    "GET /api/auth/csrf": () => json({ csrf_token: "t" }),
    "GET /api/cart": () => json(CART),
    "GET /api/countries": () => json(COUNTRIES),
    "POST /api/cart/quote": quoteFor,
    ...routes,
  });
}

const summary = async () =>
  within(await screen.findByRole("complementary", { name: "Order summary" }));

describe("CheckoutView", () => {
  it("asks a visitor to log in first, and brings them back here", async () => {
    fakeStoreApi({
      "GET /api/auth/session": () => json({ user: null }),
      "GET /api/cart": () => json(CART),
    });
    renderPage(<CheckoutView />);
    const login = await within(screen.getByRole("main")).findByRole("link", { name: "Log in" });
    expect(login.getAttribute("href")).toBe("/login?next=%2Fcheckout");
  });

  it("quotes the newest address, and quotes again when another is picked", async () => {
    const server = signedIn({ "GET /api/addresses": () => json([MANILA, BOSTON]) });
    const { user } = renderPage(<CheckoutView />);

    expect(await (await summary()).findByText("$52")).toBeTruthy(); // $30 + $22 to the Philippines
    expect(screen.getByRole("radio", { name: /Quezon City/ })).toHaveProperty("checked", true);

    await user.click(screen.getByRole("radio", { name: /Boston/ }));
    expect(await (await summary()).findByText("$36")).toBeTruthy(); // $30 + $6 in the US
    expect((await summary()).getByText("$6")).toBeTruthy();
    const quotes = server.to("/api/cart/quote");
    expect(await quotes.at(-1)?.json()).toEqual({ address_id: BOSTON.id });
  });

  it("starts with the form when there are no saved addresses, and quotes the one saved", async () => {
    const server = signedIn({
      "GET /api/addresses": () => json([]),
      "POST /api/addresses": () => json(MANILA, 201),
    });
    const { user } = renderPage(<CheckoutView />);
    const form = await screen.findByRole("form", { name: "New address" });
    expect((await summary()).getByText("Choose an address")).toBeTruthy();

    const field = within(form);
    await user.type(field.getByLabelText("Full name"), MANILA.name);
    await user.type(field.getByLabelText("Address"), MANILA.line1);
    await user.type(field.getByLabelText("City"), MANILA.city);
    await user.type(field.getByLabelText("State or province (optional)"), MANILA.region!);
    await user.type(field.getByLabelText("Postal code"), MANILA.postal_code);
    await user.selectOptions(field.getByLabelText("Country"), "PH");
    await user.click(field.getByRole("button", { name: "Save address" }));

    expect(await (await summary()).findByText("$52")).toBeTruthy();
    expect(screen.queryByRole("form", { name: "New address" })).toBeNull();
    expect(screen.getByRole("radio", { name: /Quezon City/ })).toHaveProperty("checked", true);
    expect(await server.to("/api/addresses").find((r) => r.method === "POST")?.json()).toEqual({
      name: MANILA.name,
      line1: MANILA.line1,
      line2: null,
      city: MANILA.city,
      region: MANILA.region,
      postal_code: MANILA.postal_code,
      country: "PH",
    });
  });

  it("shows the store's message when an address can't be saved", async () => {
    signedIn({
      "GET /api/addresses": () => json([MANILA]),
      "POST /api/addresses": () =>
        apiError(409, "address_limit", "You can save up to 20 addresses. Remove one first."),
    });
    const { user } = renderPage(<CheckoutView />);
    await user.click(await screen.findByRole("button", { name: "Add a new address" }));
    const field = within(screen.getByRole("form", { name: "New address" }));
    await user.type(field.getByLabelText("Full name"), "A");
    await user.type(field.getByLabelText("Address"), "B");
    await user.type(field.getByLabelText("City"), "C");
    await user.type(field.getByLabelText("Postal code"), "D");
    await user.selectOptions(field.getByLabelText("Country"), "US");
    await user.click(field.getByRole("button", { name: "Save address" }));

    expect((await field.findByRole("alert")).textContent).toBe(
      "You can save up to 20 addresses. Remove one first.",
    );
  });

  it("tells a visitor with an empty cart that, not to log in", async () => {
    fakeStoreApi({
      "GET /api/auth/session": () => json({ user: null }),
      "GET /api/cart": () => json(EMPTY),
    });
    renderPage(<CheckoutView />);
    expect(await screen.findByText("Your cart is empty.")).toBeTruthy();
  });

  describe("paying (fake provider)", () => {
    const ORDER_ID = "0b0b0b0b-0000-4000-8000-00000000000a";
    const ORDER = {
      id: ORDER_ID,
      status: "pending_payment",
      items: [],
      ship_to: MANILA,
      subtotal_cents: 3000,
      promo_code: null,
      discount_cents: 0,
      shipping_cents: 2200,
      total_cents: 5200,
      currency: "USD",
    };
    const PAY = `/api/orders/${ORDER_ID}/pay`;

    function shop(pay: () => Response, checkout: () => Response = () => json(ORDER, 201)) {
      return signedIn({
        "GET /api/addresses": () => json([MANILA]),
        "GET /api/payments/config": () => json({ provider: "fake", publishable_key: null }),
        "POST /api/cart/checkout": checkout,
        [`POST ${PAY}`]: pay,
      });
    }

    const placeOrder = async () => screen.findByRole("button", { name: "Place order · $52" });

    it("checks out the quoted total, pays with the chosen card, and says thanks", async () => {
      const server = shop(() =>
        json({ order_id: ORDER_ID, status: "paid", client_secret: null, message: "Order placed." }),
      );
      const { user } = renderPage(<CheckoutView />);

      await user.click(await placeOrder());

      expect(
        (await screen.findByRole("heading", { name: "Thank you, your order is placed." })),
      ).toBeTruthy();
      expect(screen.getByText("We charged $52 to your card.")).toBeTruthy();
      expect(await server.to("/api/cart/checkout")[0]?.json()).toEqual({
        address_id: MANILA.id,
        expected_total_cents: 5200,
      });
      expect(await server.to(PAY)[0]?.json()).toEqual({ confirmation_token: "fake_visa" });
      // The paid cart is closed: the header badge asks for the new, empty one.
      expect(server.to("/api/cart").length).toBeGreaterThan(1);
    });

    it("shows the decline and keeps the form for another card", async () => {
      const server = shop(() =>
        json({
          order_id: ORDER_ID,
          status: "declined",
          client_secret: null,
          message: "Your card was declined. Try another card.",
        }),
      );
      const { user } = renderPage(<CheckoutView />);
      await user.selectOptions(await screen.findByLabelText("Test card"), "fake_declined");

      await user.click(await placeOrder());

      const form = within(screen.getByRole("form", { name: "Payment" }));
      expect((await form.findByRole("alert")).textContent).toBe(
        "Your card was declined. Try another card.",
      );
      expect(await server.to(PAY)[0]?.json()).toEqual({ confirmation_token: "fake_declined" });
      expect(form.getByRole("button", { name: "Place order · $52" })).toHaveProperty(
        "disabled",
        false,
      );
    });

    it("tells the customer when the total moved, and doesn't pay", async () => {
      const server = shop(
        () => json({}),
        () =>
          apiError(
            409,
            "total_changed",
            "Your total is now $55. Check it and place your order again.",
          ),
      );
      const { user } = renderPage(<CheckoutView />);
      const quotesBefore = server.to("/api/cart/quote").length;

      await user.click(await placeOrder());

      expect(
        (await screen.findByText("Your total is now $55. Check it and place your order again.")),
      ).toBeTruthy();
      expect(server.to(PAY)).toHaveLength(0);
      // The cart is fetched again, and with it the quote: the new total shows before a retry.
      await vi.waitFor(() =>
        expect(server.to("/api/cart/quote").length).toBeGreaterThan(quotesBefore),
      );
    });

    it("waits for the bank when the card asks for 3D Secure", async () => {
      shop(() =>
        json({
          order_id: ORDER_ID,
          status: "requires_action",
          client_secret: "fake_pi_secret",
          message: "Your bank wants to confirm it's you.",
        }),
      );
      const { user } = renderPage(<CheckoutView />);
      await user.selectOptions(await screen.findByLabelText("Test card"), "fake_3ds");
      await user.click(await placeOrder());
      expect(
        (await screen.findByRole("heading", { name: "We're confirming your payment." })),
      ).toBeTruthy();
    });
  });

  it("has nothing to check out with an empty cart", async () => {
    const server = signedIn({ "GET /api/cart": () => json(EMPTY), "GET /api/addresses": () => json([MANILA]) });
    renderPage(<CheckoutView />);
    expect(await screen.findByText("Your cart is empty.")).toBeTruthy();
    expect(server.to("/api/cart/quote")).toHaveLength(0);
  });
});
