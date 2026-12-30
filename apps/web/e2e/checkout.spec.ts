import { randomUUID } from "node:crypto";

import { expect, test, type APIRequestContext, type Page } from "@playwright/test";

/**
 * A customer buys something, start to finish, in a real browser against the running stack:
 * sign up, add to cart, add an address, pay with a test card, get the confirmation email.
 * The fake payment provider stands in for Stripe (ADR-0014).
 */

const MAILPIT = process.env.E2E_MAILPIT_URL ?? "http://localhost:8025";
const PRODUCT = "/p/open-when-letters"; // $22, from the seeded catalog (store_api/catalog.py)

test.beforeAll(async ({ request }) => {
  // Against a store taking real (sandbox) payments these tests would fail confusingly.
  const config = (await (await request.get("/api/payments/config")).json()) as { provider: string };
  expect(config.provider, "start the store with `make e2e-up` (fake payments)").toBe("fake");
});

async function signUp(page: Page): Promise<string> {
  const email = `e2e-${randomUUID()}@example.com`;
  await page.goto("/signup");
  await page.getByLabel("Email").fill(email);
  await page.getByLabel("Password").fill("correct-horse-battery");
  await page.getByRole("button", { name: "Create account" }).click();
  await expect(page.getByRole("button", { name: "Log out" })).toBeVisible();
  return email;
}

async function addToCartAndCheckOut(page: Page): Promise<void> {
  await page.goto(PRODUCT);
  await page.getByRole("button", { name: "Add to cart" }).click();
  await expect(page.getByRole("link", { name: "Cart, 1 item" })).toBeVisible();

  await page.goto("/checkout");
  await page.getByLabel("Full name").fill("Robin Weber");
  await page.getByLabel("Address", { exact: true }).fill("Torstrasse 12");
  await page.getByLabel("City").fill("Berlin");
  await page.getByLabel("Postal code").fill("10119");
  await page.getByLabel("Country").selectOption({ label: "Germany" });
  await page.getByRole("button", { name: "Save address" }).click();
  // $22 + $18 shipping to Europe (ADR-0010).
  await expect(page.getByRole("button", { name: "Place order · $40" })).toBeEnabled();
}

async function pay(page: Page, card: string): Promise<void> {
  await page.getByLabel("Test card").selectOption({ label: card });
  await page.getByRole("button", { name: "Place order · $40" }).click();
}

type MailpitMessage = { ID: string; Subject: string; To: { Address: string }[] };

async function emailsTo(request: APIRequestContext, address: string): Promise<MailpitMessage[]> {
  const response = await request.get(`${MAILPIT}/api/v1/search`, {
    params: { query: `to:"${address}"` },
  });
  expect(response.ok()).toBe(true);
  const body = (await response.json()) as { messages: MailpitMessage[] };
  return body.messages;
}

test("a paid order thanks the customer and emails a confirmation", async ({ page, request }) => {
  const email = await signUp(page);
  await addToCartAndCheckOut(page);
  const checkout = page.waitForResponse("**/api/cart/checkout");
  await pay(page, "Visa - pays");
  const order = ((await (await checkout).json()) as { id: string }).id;

  const placed = page.getByRole("main").getByRole("status");
  await expect(placed.getByRole("heading")).toHaveText("Thank you, your order is placed.");
  await expect(placed).toContainText("We charged $40 to your card.");
  await expect(page.getByRole("link", { name: "Cart, 0 items" })).toBeVisible();
  const number = (await placed.locator(".font-mono").textContent()) ?? "";
  expect(number).toMatch(/^[0-9a-f]{8}$/);

  // Queued with the payment, sent by store-worker within a second or two.
  await expect
    .poll(async () => (await emailsTo(request, email)).map((m) => m.Subject), { timeout: 15_000 })
    .toEqual([`Your Spool order ${number} is confirmed`]);

  // store-worker has started on the parcel too (it ships a day later).
  await expect
    .poll(async () => {
      const detail = (await (await page.request.get(`/api/orders/${order}`)).json()) as {
        shipments: { status: string }[];
      };
      return detail.shipments.map((shipment) => shipment.status);
    })
    .toEqual(["processing"]);
});

test("a declined card keeps the cart, and another card can pay", async ({ page, request }) => {
  const email = await signUp(page);
  await addToCartAndCheckOut(page);
  await pay(page, "Mastercard - declined");

  // The same words for every decline reason (card testers learn nothing). Inside the payment
  // form: Next.js has its own, empty, role="alert" (the route announcer).
  const form = page.getByRole("form", { name: "Payment" });
  await expect(form.getByRole("alert")).toHaveText("Your card was declined. Try another card.");
  await expect(page.getByRole("link", { name: "Cart, 1 item" })).toBeVisible();

  await pay(page, "Visa - pays");
  const placed = page.getByRole("main").getByRole("status");
  await expect(placed.getByRole("heading")).toHaveText("Thank you, your order is placed.");
  const number = (await placed.locator(".font-mono").textContent()) ?? "";

  // Exactly one email, for the paid order: the declined attempt queued none.
  await expect
    .poll(async () => (await emailsTo(request, email)).map((m) => m.Subject), { timeout: 15_000 })
    .toEqual([`Your Spool order ${number} is confirmed`]);
});

test("after a lost answer, trying again finds the order paid and charges nothing more", async ({
  page,
  request,
}) => {
  const email = await signUp(page);
  await addToCartAndCheckOut(page);
  const payments: string[] = [];
  page.on("request", (sent) => {
    if (sent.method() === "POST" && sent.url().endsWith("/pay")) payments.push(sent.url());
  });
  // The card is charged, but the store never hears back: the customer is told to try again.
  const firstCheckout = page.waitForResponse("**/api/cart/checkout");
  await pay(page, "Visa - pays, but the answer is lost");
  const firstOrder = ((await (await firstCheckout).json()) as { id: string }).id;
  const form = page.getByRole("form", { name: "Payment" });
  await expect(form.getByRole("alert")).toHaveText(
    "We couldn't reach our payment provider. Try again in a moment.",
  );

  // Before ADR-0017 this checked out a second order and charged the second card too.
  await pay(page, "Visa - pays");
  const placed = page.getByRole("main").getByRole("status");
  await expect(placed.getByRole("heading")).toHaveText("Thank you, your order is placed.");
  await expect(placed).toContainText("We charged $40 to your card.");
  await expect(page.getByRole("link", { name: "Cart, 0 items" })).toBeVisible();
  const number = (await placed.locator(".font-mono").textContent()) ?? "";
  expect(number).toBe(firstOrder.slice(0, 8)); // the order that was charged, not a new one
  expect(payments).toHaveLength(1); // the retry charged no card

  // One paid order, so one email.
  await expect
    .poll(async () => (await emailsTo(request, email)).map((m) => m.Subject), { timeout: 15_000 })
    .toEqual([`Your Spool order ${number} is confirmed`]);
});

test("a gift goes to someone else with a message, and the email says so", async ({
  page,
  request,
}) => {
  const email = await signUp(page);
  await page.goto(PRODUCT);
  await page.getByRole("button", { name: "Add to cart" }).click();
  await expect(page.getByRole("link", { name: "Cart, 1 item" })).toBeVisible();

  await page.goto("/checkout");
  await page.getByRole("radio", { name: /A gift for someone else/ }).check();
  await expect(page.getByRole("heading", { name: "Their address" })).toBeVisible();
  await page.getByLabel("Recipient's full name").fill("Sam Rivera");
  await page.getByLabel("Address", { exact: true }).fill("12 Rose St.");
  await page.getByLabel("City").fill("Quezon City");
  await page.getByLabel("Postal code").fill("1100");
  await page.getByLabel("Country").selectOption({ label: "Philippines" });
  await page.getByRole("button", { name: "Save address" }).click();
  await page.getByLabel("Message for the card (optional)").fill("Happy anniversary!\nSee you soon");
  // $22 + $22 shipping to the Philippines (ADR-0010).
  await page.getByLabel("Test card").selectOption({ label: "Visa - pays" });
  await page.getByRole("button", { name: "Place order · $44" }).click();

  const placed = page.getByRole("main").getByRole("status");
  await expect(placed.getByRole("heading")).toHaveText("Thank you, your order is placed.");
  await expect(placed).toContainText("We'll send it to Sam Rivera as a gift.");

  // The buyer's confirmation says where the gift goes, with the message as written.
  await expect.poll(async () => (await emailsTo(request, email)).length, { timeout: 15_000 }).toBe(1);
  const [message] = await emailsTo(request, email);
  const raw = await (await request.get(`${MAILPIT}/view/${message?.ID}.txt`)).text();
  const text = raw.replaceAll("\r\n", "\n"); // email lines end in CRLF
  expect(text).toContain("A gift for:\nSam Rivera");
  expect(text).toContain("Your message:\n  Happy anniversary!\n  See you soon");
  expect(text).toContain("Prices are left off the packing slip.");
});

test("flowers arrive on the day the customer picks", async ({ page, request }) => {
  const email = await signUp(page);
  await page.goto("/p/sunday-peonies"); // $68, delivered by a local florist
  await page.getByRole("button", { name: "Add to cart" }).click();
  await expect(page.getByRole("link", { name: "Cart, 1 item" })).toBeVisible();

  await page.goto("/checkout");
  await page.getByLabel("Full name").fill("Robin Weber");
  await page.getByLabel("Address", { exact: true }).fill("Torstrasse 12");
  await page.getByLabel("City").fill("Berlin");
  await page.getByLabel("Postal code").fill("10119");
  await page.getByLabel("Country").selectOption({ label: "Germany" });
  await page.getByRole("button", { name: "Save address" }).click();

  // The earliest day is filled in; the customer could pick another.
  const day = page.getByLabel("Delivery date");
  await expect(day).not.toHaveValue("");
  const chosen = await day.inputValue();
  await page.getByLabel("Test card").selectOption({ label: "Visa - pays" });
  await page.getByRole("button", { name: "Place order · $86" }).click(); // $68 + $18 to Europe
  await expect(page.getByRole("main").getByRole("status").getByRole("heading")).toHaveText(
    "Thank you, your order is placed.",
  );

  const spelled = new Date(`${chosen}T00:00:00`).toLocaleDateString("en-US", {
    weekday: "long",
    month: "long",
    day: "numeric",
    year: "numeric",
  });
  await expect.poll(async () => (await emailsTo(request, email)).length, { timeout: 15_000 }).toBe(1);
  const [message] = await emailsTo(request, email);
  const raw = await (await request.get(`${MAILPIT}/view/${message?.ID}.txt`)).text();
  expect(raw.replaceAll("\r\n", "\n")).toContain(`Flowers arrive on ${spelled}.`);
});

test("two engravings of one bracelet stay two lines, from the product page to the email", async ({
  page,
  request,
}) => {
  const email = await signUp(page);
  await page.goto("/p/coordinates-bracelet"); // $64
  // By role, which skips hidden elements: while the page streams in, the server's copy of the
  // field can still be in the DOM, hidden, next to the one the browser rendered.
  const engraving = page.getByRole("textbox", { name: "Engraving (optional)" });
  const added = page.getByRole("form", { name: "Add to cart" }).getByRole("status");
  await engraving.fill("Us 🌙");
  await page.getByRole("button", { name: "Add to cart" }).click();
  await expect(added).toContainText("not emoji or symbols");
  for (const [text, badge] of [
    ["52.52° N, 13.40° E", "Cart, 1 item"],
    ["14.59° N, 120.98° E", "Cart, 2 items"],
  ] as const) {
    await engraving.fill(text);
    await page.getByRole("button", { name: "Add to cart" }).click();
    await expect(page.getByRole("link", { name: badge })).toBeVisible();
  }

  await page.goto("/checkout");
  await page.getByLabel("Full name").fill("Robin Weber");
  await page.getByLabel("Address", { exact: true }).fill("Torstrasse 12");
  await page.getByLabel("City").fill("Berlin");
  await page.getByLabel("Postal code").fill("10119");
  await page.getByLabel("Country").selectOption({ label: "Germany" });
  await page.getByRole("button", { name: "Save address" }).click();
  await expect(page.getByText("Engraved: 14.59° N, 120.98° E")).toBeVisible();
  await page.getByRole("button", { name: "Place order · $146" }).click(); // 2 x $64 + $18
  await expect(page.getByRole("main").getByRole("status").getByRole("heading")).toHaveText(
    "Thank you, your order is placed.",
  );

  await expect.poll(async () => (await emailsTo(request, email)).length, { timeout: 15_000 }).toBe(1);
  const [message] = await emailsTo(request, email);
  const text = await (await request.get(`${MAILPIT}/view/${message?.ID}.txt`)).text();
  expect(text).toContain("Engraved: 52.52° N, 13.40° E");
  expect(text).toContain("Engraved: 14.59° N, 120.98° E");
});

test("an e-gift card is emailed to its recipient, with no address and no shipping", async ({
  page,
  request,
}) => {
  const buyer = await signUp(page);
  const recipient = `sam-${randomUUID()}@example.com`;
  await page.goto("/p/gift-card-50");
  await page.getByRole("button", { name: "Add to cart" }).click();
  await expect(page.getByRole("link", { name: "Cart, 1 item" })).toBeVisible();

  await page.goto("/checkout");
  await page.getByLabel("Recipient's email").fill(recipient);
  await page.getByLabel("Your name").fill("Robin");
  await page.getByLabel("Message in the email (optional)").fill("Happy birthday!");
  await page.getByRole("button", { name: "Place order · $50" }).click();
  const placed = page.getByRole("main").getByRole("status");
  await expect(placed).toContainText(`We'll email the gift card to ${recipient} right away.`);

  await expect
    .poll(async () => (await emailsTo(request, recipient)).map((m) => m.Subject), {
      timeout: 15_000,
    })
    .toEqual(["Robin sent you a $50 Spool gift card"]);
  const textOf = async (address: string) => {
    const [message] = await emailsTo(request, address);
    return (await request.get(`${MAILPIT}/view/${message?.ID}.txt`)).text();
  };
  const gift = await textOf(recipient);
  expect(gift).toContain("Happy birthday!");
  const code = /SPOOL(-[2-9A-Z]{4}){4}/.exec(gift)?.[0] ?? "";
  expect(code).not.toBe("");

  // The buyer hears where it went, but never sees the code.
  await expect.poll(async () => (await emailsTo(request, buyer)).length, { timeout: 15_000 }).toBe(1);
  const confirmation = await textOf(buyer);
  expect(confirmation).toContain(`Your gift card goes to ${recipient} right away.`);
  expect(confirmation).not.toContain(code);
});

test("a gift card pays for all of one order and part of the next, on the recipient's account", async ({
  page,
  browser,
  request,
}) => {
  // Someone buys Sam a $50 card.
  const buying = await browser.newContext();
  const buyer = await buying.newPage();
  await signUp(buyer);
  await buyer.goto("/p/gift-card-50");
  await buyer.getByRole("button", { name: "Add to cart" }).click();
  await expect(buyer.getByRole("link", { name: "Cart, 1 item" })).toBeVisible();
  const recipient = `sam-${randomUUID()}@example.com`;
  await buyer.goto("/checkout");
  await buyer.getByLabel("Recipient's email").fill(recipient);
  await buyer.getByLabel("Your name").fill("Robin");
  await buyer.getByRole("button", { name: "Place order · $50" }).click();
  await expect(buyer.getByRole("main").getByRole("status").getByRole("heading")).toHaveText(
    "Thank you, your order is placed.",
  );
  await buying.close();
  await expect
    .poll(async () => (await emailsTo(request, recipient)).length, { timeout: 15_000 })
    .toBe(1);
  const [gift] = await emailsTo(request, recipient);
  const text = await (await request.get(`${MAILPIT}/view/${gift?.ID}.txt`)).text();
  const code = /SPOOL(-[2-9A-Z]{4}){4}/.exec(text)?.[0] ?? "";
  expect(code).not.toBe("");

  // Sam, on another account, spends it. A typo first.
  const sam = await signUp(page);
  await addToCartAndCheckOut(page); // $40
  const summary = page.getByRole("complementary", { name: "Order summary" });
  await summary.getByLabel("Gift card code").fill("SPOOL-2222-2222-2222-2222");
  await summary.getByRole("button", { name: "Apply" }).click();
  await expect(summary.getByRole("alert")).toHaveText("That gift card code isn't valid.");
  await summary.getByLabel("Gift card code").fill(code.toLowerCase());
  await summary.getByRole("button", { name: "Apply" }).click();
  await expect(summary).toContainText(`Gift card ending in ${code.slice(-4)}`);
  await expect(summary).toContainText("$10 stays on your gift card for next time.");
  await expect(page.getByLabel("Test card")).toHaveCount(0);
  await page.getByRole("button", { name: "Place order", exact: true }).click();
  const placed = page.getByRole("main").getByRole("status");
  await expect(placed).toContainText("Your gift card paid for all of it: $40.");

  await page.getByRole("link", { name: "Gift card balance" }).click();
  await page.getByLabel("Gift card code").fill(code);
  await page.getByRole("button", { name: "Check balance" }).click();
  await expect(page.getByRole("main").getByRole("status")).toContainText("$10");
  await page.getByRole("link", { name: "Browse gifts" }).click();

  // The next order: $10 is left, and the card pays the rest. Only by links, so nothing reloads
  // and a checkout that remembered the first order would show.
  await page.getByRole("main").getByRole("link", { name: /Keepsakes/ }).click();
  await page.getByRole("link", { name: /Open-when letter set/ }).click();
  await page.getByRole("button", { name: "Add to cart" }).click();
  await page.getByRole("link", { name: "Cart, 1 item" }).click();
  await page.getByRole("link", { name: "Checkout" }).click();
  await expect(page.getByRole("button", { name: "Place order · $40" })).toBeEnabled();
  await summary.getByLabel("Gift card code").fill(code);
  await summary.getByRole("button", { name: "Apply" }).click();
  await page.getByLabel("Test card").selectOption({ label: "Mastercard - declined" });
  await page.getByRole("button", { name: "Place order · $30" }).click();
  await expect(page.getByRole("form", { name: "Payment" }).getByRole("alert")).toHaveText(
    "Your card was declined. Try another card.",
  );
  await page.getByLabel("Test card").selectOption({ label: "Visa - pays" });
  await page.getByRole("button", { name: "Place order · $30" }).click();
  await expect(placed).toContainText("Your gift card paid $10, and we charged $30 to your card.");

  await expect.poll(async () => (await emailsTo(request, sam)).length, { timeout: 15_000 }).toBe(2);
});
