import { fireEvent, screen, within } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import type { Cart } from "@/components/cart-provider";
import {
  type Address,
  CheckoutView,
  POLL_EVERY_MS,
  POLL_FOR_MS,
} from "@/components/checkout-view";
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
  fulfillment: "ship" as const,
};
const CART: Cart = {
  lines: [
    {
      id: "line-mug",
      product: MUG,
      engraving: null,
      quantity: 2,
      line_total_cents: 3000,
      available: true,
    },
  ],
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
  { code: "US", name: "United States", in_sentence: "the United States", shipping_cents: 600 },
  { code: "PH", name: "Philippines", in_sentence: "the Philippines", shipping_cents: 2200 },
];
const SHIPPING: Record<string, number> = { [MANILA.id]: 2200, [BOSTON.id]: 600 };

async function quoteFor(request: Request) {
  const { address_id } = (await request.clone().json()) as { address_id: string };
  const ship_to = [MANILA, BOSTON].find((a) => a.id === address_id)!;
  const shipping_cents = SHIPPING[address_id]!;
  return json({
    cart: CART,
    ship_to,
    deliveries: 1,
    shipping_cents,
    total_cents: CART.items_total_cents + shipping_cents,
    gift_card: null,
    card_amount_cents: CART.items_total_cents + shipping_cents,
    flower_window: null,
  });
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
    expect(await quotes.at(-1)?.json()).toEqual({ address_id: BOSTON.id, gift_card_code: null });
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
      gift_card_cents: 0,
      card_amount_cents: 5200,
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
        gift: null,
        delivery_date: null,
        gift_cards: null,
        pay_with_gift_card: null,
      });
      expect(await server.to(PAY)[0]?.json()).toEqual({
        confirmation_token: expect.stringMatching(/^fake_visa\.[0-9a-f]{8}$/),
      });
      // The paid cart is closed: the header badge asks for the new, empty one.
      expect(server.to("/api/cart").length).toBeGreaterThan(1);
    });

    it("says the order is being confirmed when the store holds the money for a review", async () => {
      const server = shop(() =>
        json({
          order_id: ORDER_ID,
          status: "in_review",
          client_secret: null,
          message: "We're confirming your order.",
        }),
      );
      const { user } = renderPage(<CheckoutView />);

      await user.click(await placeOrder());

      expect(
        await screen.findByRole("heading", { name: "Thanks, we're confirming your order." }),
      ).toBeTruthy();
      expect(
        screen.getByText(
          "We've placed a hold of $52 on your card and will charge it once your order is confirmed. We'll email you then.",
        ),
      ).toBeTruthy();
      // Nothing says why: no fraud check, no rule.
      expect(screen.queryByText(/review|fraud|risk/i)).toBeNull();
      // The held cart is closed too: the header badge asks for the new, empty one.
      expect(server.to("/api/cart").length).toBeGreaterThan(1);
    });

    it("sends a gift with its message, and says who it goes to", async () => {
      const server = shop(
        () =>
          json({ order_id: ORDER_ID, status: "paid", client_secret: null, message: "Order placed." }),
        () => json({ ...ORDER, gift: { message: "Happy birthday!", hide_prices: true } }, 201),
      );
      const { user } = renderPage(<CheckoutView />);

      expect(await screen.findByRole("heading", { name: "Ship to" })).toBeTruthy();
      await user.click(screen.getByRole("radio", { name: /A gift for someone else/ }));
      expect(screen.getByRole("heading", { name: "Their address" })).toBeTruthy();
      const message = screen.getByLabelText("Message for the card (optional)");
      await user.type(message, "Happy birthday!");
      expect(screen.getByText("15/250")).toBeTruthy();
      expect(screen.getByLabelText("Leave prices off the packing slip")).toHaveProperty(
        "checked",
        true,
      );
      await user.click(await placeOrder());

      expect(await screen.findByText(`We'll send it to ${MANILA.name} as a gift.`)).toBeTruthy();
      expect(await server.to("/api/cart/checkout")[0]?.json()).toEqual({
        address_id: MANILA.id,
        expected_total_cents: 5200,
        gift: { message: "Happy birthday!", hide_prices: true },
        delivery_date: null,
        gift_cards: null,
        pay_with_gift_card: null,
      });
    });

    it("says what's wrong with a gift message the store won't keep", async () => {
      const server = shop(
        () => json({}),
        () =>
          json(
            {
              error: {
                code: "validation_failed",
                message: "Some fields are invalid.",
                fields: [{ field: "gift.message", message: "Keep it to 6 lines." }],
              },
            },
            422,
          ),
      );
      const { user } = renderPage(<CheckoutView />);
      await user.click(await screen.findByRole("radio", { name: /A gift for someone else/ }));

      await user.click(await placeOrder());

      const form = within(screen.getByRole("form", { name: "Payment" }));
      expect((await form.findByRole("alert")).textContent).toBe("Gift message: Keep it to 6 lines.");
      expect(server.to(PAY)).toHaveLength(0);
    });

    it("asks when the flowers should arrive, and sends that day", async () => {
      // Peonies and something else: a florist's delivery and a parcel, shipping paid twice.
      const server = shop(
        () =>
          json({ order_id: ORDER_ID, status: "paid", client_secret: null, message: "Order placed." }),
        () => json({ ...ORDER, delivery_date: "2027-01-12" }, 201),
      );
      server.routes["POST /api/cart/quote"] = () =>
        json({
          cart: CART,
          ship_to: MANILA,
          deliveries: 2,
          shipping_cents: 4400,
          total_cents: CART.items_total_cents + 4400,
          gift_card: null,
          card_amount_cents: CART.items_total_cents + 4400,
          flower_window: { earliest: "2027-01-09", latest: "2027-03-09", delivers_on_sundays: false },
        });
      const { user } = renderPage(<CheckoutView />);

      const day = await screen.findByLabelText("Delivery date");
      expect(day).toHaveProperty("value", "2027-01-09"); // the earliest, until one is picked
      expect((await summary()).getByText("Shipping (2 deliveries)")).toBeTruthy();
      expect(
        screen.getByText(/any day but Sunday in the Philippines\. Anything else in your order/),
      ).toBeTruthy();

      fireEvent.change(day, { target: { value: "2027-01-10" } }); // a Sunday
      expect((await screen.findAllByRole("alert")).map((a) => a.textContent)).toContain(
        "Florists in the Philippines don't deliver on Sundays. Pick another day.",
      );
      const place = screen.getByRole("button", { name: "Place order · $74" });
      expect(place).toHaveProperty("disabled", true);

      fireEvent.change(day, { target: { value: "2027-01-12" } });
      expect(place).toHaveProperty("disabled", false);
      await user.click(place);

      await screen.findByRole("heading", { name: "Thank you, your order is placed." });
      expect(await server.to("/api/cart/checkout")[0]?.json()).toMatchObject({
        delivery_date: "2027-01-12",
      });
    });

    it("asks who an e-gift card is for, and no address, when nothing ships", async () => {
      const card = {
        ...MUG,
        slug: "gift-card-50",
        title: "$50 e-gift card",
        fulfillment: "digital" as const,
        price_cents: 5000,
      };
      const cart: Cart = {
        ...CART,
        lines: [{ ...CART.lines[0]!, product: card, quantity: 2, line_total_cents: 10000 }],
        subtotal_cents: 10000,
        items_total_cents: 10000,
      };
      let refused = true;
      const server = shop(
        () =>
          json({ order_id: ORDER_ID, status: "paid", client_secret: null, message: "Order placed." }),
        () => {
          if (refused) {
            refused = false;
            const reason = "value is not a valid email address: it must have an @-sign.";
            const fields = [{ field: "gift_cards.recipient_email", message: reason }];
            return json({ error: { code: "validation_failed", message: "x", fields } }, 422);
          }
          const gift_cards = {
            recipient_email: "sam@example.com",
            sender_name: "Alex",
            message: null,
            send_on: "2027-02-14",
          };
          return json({ ...ORDER, ship_to: null, total_cents: 10000, card_amount_cents: 10000, gift_cards }, 201);
        },
      );
      server.routes["GET /api/cart"] = () => json(cart);
      server.routes["GET /api/addresses"] = () => json([]);
      server.routes["POST /api/cart/quote"] = () =>
        json({
          cart,
          ship_to: null,
          deliveries: 0,
          shipping_cents: 0,
          total_cents: 10000,
          gift_card: null,
          card_amount_cents: 10000,
          flower_window: null,
          gift_card_window: { earliest: "2027-01-09", latest: "2028-01-08" },
        });
      const { user } = renderPage(<CheckoutView />);

      const place = await screen.findByRole("button", { name: "Place order · $100" });
      expect(screen.queryByRole("heading", { name: "Ship to" })).toBeNull();
      expect(screen.queryByText("Who is this for?")).toBeNull();
      expect((await summary()).queryByText("Shipping")).toBeNull();
      expect(await server.to("/api/cart/quote")[0]?.json()).toEqual({ address_id: null, gift_card_code: null });

      await user.click(place);
      expect(
        await screen.findByText("Enter the email address the gift card should go to."),
      ).toBeTruthy();

      await user.type(screen.getByLabelText("Recipient's email"), "sam@example.com");
      await user.type(screen.getByLabelText("Your name"), "Alex");
      expect(screen.getByLabelText("Right after I pay")).toHaveProperty("checked", true);
      await user.click(screen.getByLabelText("On a later day"));
      const day = screen.getByLabelText("Send it on");
      expect(day).toHaveProperty("value", "2027-01-09");
      fireEvent.change(day, { target: { value: "2027-02-14" } });
      await user.click(place);

      expect(
        await screen.findByText(
          "We'll email the gift cards to sam@example.com on February 14, 2027.",
        ),
      ).toBeTruthy();
      expect(await server.to("/api/cart/checkout")[1]?.json()).toEqual({
        address_id: null,
        expected_total_cents: 10000,
        gift: null,
        delivery_date: null,
        gift_cards: {
          recipient_email: "sam@example.com",
          sender_name: "Alex",
          message: null,
          send_on: "2027-02-14",
        },
        pay_with_gift_card: null,
      });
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
      expect(await server.to(PAY)[0]?.json()).toEqual({
        confirmation_token: expect.stringMatching(/^fake_declined\.[0-9a-f]{8}$/),
      });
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

    it("after a lost answer, a retry that finds the order paid says thanks, not charged twice", async () => {
      // First "Place order": the store charged the card, but the answer never arrived (503).
      // Second: checkout finds the first order paid and refuses to replace it (ADR-0017).
      let checkouts = 0;
      const server = shop(
        () => apiError(503, "payment_unavailable", "We couldn't reach our payment provider."),
        () =>
          ++checkouts === 1
            ? json(ORDER, 201)
            : apiError(409, "order_paid", "Your earlier payment went through."),
      );
      const { user } = renderPage(<CheckoutView />);

      await user.click(await placeOrder());
      const form = within(screen.getByRole("form", { name: "Payment" }));
      expect((await form.findByRole("alert")).textContent).toBe(
        "We couldn't reach our payment provider.",
      );
      await user.click(await placeOrder());

      expect(
        (await screen.findByRole("heading", { name: "Thank you, your order is placed." })),
      ).toBeTruthy();
      expect(screen.getByText("We charged $52 to your card.")).toBeTruthy();
      expect(screen.getByText(ORDER_ID.slice(0, 8))).toBeTruthy(); // the first order's number
      expect(server.to(PAY)).toHaveLength(1); // the retry paid nothing
    });

    describe("with a gift card", () => {
      const CODE = "SPOOL-7K3M-Q9TX-2BHV-W4PC";
      const PAID = { order_id: ORDER_ID, status: "paid", client_secret: null, message: "Order placed." };

      /** A shop where CODE is worth `balance()` cents; every other code is wrong. */
      function giftShop(balance: () => number, checkout?: () => Response) {
        const covered = () => Math.min(balance(), 5200);
        const server = shop(
          () => json(PAID),
          checkout ??
            (() =>
              json(
                { ...ORDER, gift_card_cents: covered(), card_amount_cents: 5200 - covered() },
                201,
              )),
        );
        server.routes["POST /api/cart/quote"] = async (request) => {
          const { gift_card_code: code } = (await request.clone().json()) as {
            gift_card_code: string | null;
          };
          const plain = await quoteFor(request);
          if (code === null) return plain;
          if (code !== CODE) return apiError(400, "gift_card_invalid", "That gift card code isn't valid.");
          if (!balance()) {
            return apiError(400, "gift_card_empty", "There's no money left on this gift card.");
          }
          return json({
            ...((await plain.json()) as object),
            gift_card: { code_last4: "W4PC", amount_cents: covered(), left_cents: balance() - covered() },
            card_amount_cents: 5200 - covered(),
          });
        };
        return server;
      }

      async function apply(user: ReturnType<typeof renderPage>["user"], code: string) {
        await placeOrder(); // the first quote is in
        await user.type(screen.getByLabelText("Gift card code"), code);
        await user.click(screen.getByRole("button", { name: "Apply" }));
      }

      it("shows what it covers, and charges the payment card the rest", async () => {
        const server = giftShop(() => 5000);
        const { user } = renderPage(<CheckoutView />);
        await user.selectOptions(await screen.findByLabelText("Test card"), "fake_3ds");
        const card = screen.getByLabelText("Test card");

        await apply(user, CODE);

        const numbers = await summary();
        expect(await numbers.findByText("Gift card ending in W4PC")).toBeTruthy();
        expect(numbers.getByText("−$50")).toBeTruthy();
        expect(numbers.getByText("$52")).toBeTruthy(); // the total stays the total
        expect(numbers.getByText("$2")).toBeTruthy();
        // The very same field: what the customer typed survives applying a gift card.
        expect(screen.getByLabelText("Test card")).toBe(card);

        await user.selectOptions(card, "fake_visa");
        await user.click(screen.getByRole("button", { name: "Place order · $2" }));

        expect(
          await screen.findByText("Your gift card paid $50, and we charged $2 to your card."),
        ).toBeTruthy();
        expect(await server.to("/api/cart/checkout")[0]?.json()).toMatchObject({
          expected_total_cents: 5200,
          pay_with_gift_card: { code: CODE, expected_cents: 5000 },
        });
      });

      it("needs no card when it covers everything", async () => {
        const server = giftShop(() => 8000);
        const { user } = renderPage(<CheckoutView />);
        await apply(user, CODE);

        expect(
          await screen.findByText("Your gift card covers this order, so you don't need a card."),
        ).toBeTruthy();
        expect(screen.getByText("$28 stays on your gift card for next time.")).toBeTruthy();
        expect(screen.queryByLabelText("Test card")).toBeNull();
        await user.click(screen.getByRole("button", { name: "Place order" }));

        expect(await screen.findByText("Your gift card paid for all of it: $52.")).toBeTruthy();
        expect(await server.to(PAY)[0]?.json()).toEqual({ confirmation_token: null });
      });

      it("can be taken off again", async () => {
        giftShop(() => 8000);
        const { user } = renderPage(<CheckoutView />);
        await apply(user, CODE);

        await user.click(await screen.findByRole("button", { name: "Remove gift card" }));

        expect(await placeOrder()).toBeTruthy();
        expect(screen.getByLabelText("Gift card code")).toHaveProperty("value", "");
      });

      it("says a wrong code is wrong, and leaves the rest of the page alone", async () => {
        giftShop(() => 5000);
        const { user } = renderPage(<CheckoutView />);
        const card = await screen.findByLabelText("Test card");
        await apply(user, "SPOOL-NOPE");

        expect(await (await summary()).findByText("That gift card code isn't valid.")).toBeTruthy();
        expect(screen.getByLabelText("Gift card code")).toHaveProperty("value", "SPOOL-NOPE");
        expect(screen.getByLabelText("Test card")).toBe(card);
        await vi.waitFor(() =>
          expect(screen.getByRole("button", { name: "Place order · $52" })).toHaveProperty(
            "disabled",
            false,
          ),
        );
      });

      it("drops a card that was used up before Place order, and says why", async () => {
        let balance = 5000;
        const server = giftShop(
          () => balance,
          () => {
            balance = 0;
            return apiError(400, "gift_card_empty", "There's no money left on this gift card.");
          },
        );
        const { user } = renderPage(<CheckoutView />);
        await apply(user, CODE);
        await user.click(await screen.findByRole("button", { name: "Place order · $2" }));

        expect(
          await screen.findByText(
            "Your gift card can't be used anymore. Check your total and try again.",
          ),
        ).toBeTruthy();
        expect(
          await (await summary()).findByText("There's no money left on this gift card."),
        ).toBeTruthy();
        expect(await placeOrder()).toBeTruthy(); // the full total again
        expect(server.to(PAY)).toHaveLength(0);
      });
    });

    describe("after 3D Secure", () => {
      // Fake timers that still move with real time, so user-event works; the tests jump ahead
      // to the next poll with advanceTimersByTimeAsync.
      beforeEach(() => vi.useFakeTimers({ shouldAdvanceTime: true }));
      afterEach(() => vi.useRealTimers());

      const ORDER_URL = `GET /api/orders/${ORDER_ID}`;
      const waitingForBank = () =>
        json({
          order_id: ORDER_ID,
          status: "requires_action",
          client_secret: "fake_pi_secret",
          message: "Your bank wants to confirm it's you.",
        });
      const orderIn = (status: string) => json({ ...ORDER, status, created_at: "2026-12-15T10:00:00Z", shipments: [] });

      async function payWith3ds(statuses: string[]) {
        const answers = [...statuses];
        const server = shop(waitingForBank);
        server.routes[ORDER_URL] = () => orderIn(answers.length > 1 ? answers.shift()! : answers[0]!);
        const view = renderPage(<CheckoutView />);
        await view.user.selectOptions(await screen.findByLabelText("Test card"), "fake_3ds");
        await view.user.click(await placeOrder());
        await screen.findByRole("heading", { name: "We're confirming your payment." });
        return server;
      }

      it("turns into the thanks once the webhook has paid the order", async () => {
        const server = await payWith3ds(["requires_action", "paid"]);

        await vi.advanceTimersByTimeAsync(POLL_EVERY_MS); // still waiting for the bank
        expect(screen.getByRole("heading", { name: "We're confirming your payment." })).toBeTruthy();
        const cartLoads = server.to("/api/cart").length;

        await vi.advanceTimersByTimeAsync(POLL_EVERY_MS);
        expect(
          await screen.findByRole("heading", { name: "Thank you, your order is placed." }),
        ).toBeTruthy();
        expect(server.to("/api/cart").length).toBeGreaterThan(cartLoads); // the badge empties

        const polls = server.to(`/api/orders/${ORDER_ID}`).length;
        await vi.advanceTimersByTimeAsync(POLL_EVERY_MS * 3);
        expect(server.to(`/api/orders/${ORDER_ID}`)).toHaveLength(polls); // polling stopped
      });

      it("says the order is being confirmed once the webhook has put it in review", async () => {
        const server = await payWith3ds(["in_review"]);
        const cartLoads = server.to("/api/cart").length;

        await vi.advanceTimersByTimeAsync(POLL_EVERY_MS);
        expect(
          await screen.findByRole("heading", { name: "Thanks, we're confirming your order." }),
        ).toBeTruthy();
        expect(server.to("/api/cart").length).toBeGreaterThan(cartLoads); // the badge empties
        const polls = server.to(`/api/orders/${ORDER_ID}`).length;
        await vi.advanceTimersByTimeAsync(POLL_EVERY_MS * 3);
        expect(server.to(`/api/orders/${ORDER_ID}`)).toHaveLength(polls); // polling stopped
      });

      it.each([
        ["the bank declines", "declined"],
        ["the store has ended the unpaid order", "canceled"],
      ])("offers checkout again when %s", async (_, status) => {
        await payWith3ds([status]);
        await vi.advanceTimersByTimeAsync(POLL_EVERY_MS);

        expect(
          await screen.findByRole("heading", { name: "Your bank didn't confirm the payment." }),
        ).toBeTruthy();
        screen.getByRole("button", { name: "Back to checkout" }).click();
        expect(await placeOrder()).toBeTruthy();
      });

      it("says the bank is slow after a minute, and stops asking", async () => {
        const server = await payWith3ds(["requires_action"]);
        await vi.advanceTimersByTimeAsync(POLL_FOR_MS + POLL_EVERY_MS);

        expect(await screen.findByText(/taking longer than usual/)).toBeTruthy();
        const polls = server.to(`/api/orders/${ORDER_ID}`).length;
        expect(polls).toBeLessThanOrEqual(POLL_FOR_MS / POLL_EVERY_MS + 1);
        await vi.advanceTimersByTimeAsync(POLL_EVERY_MS * 3);
        expect(server.to(`/api/orders/${ORDER_ID}`)).toHaveLength(polls);
      });
    });
  });

  it("has nothing to check out with an empty cart", async () => {
    const server = signedIn({ "GET /api/cart": () => json(EMPTY), "GET /api/addresses": () => json([MANILA]) });
    renderPage(<CheckoutView />);
    expect(await screen.findByText("Your cart is empty.")).toBeTruthy();
    expect(server.to("/api/cart/quote")).toHaveLength(0);
  });
});
