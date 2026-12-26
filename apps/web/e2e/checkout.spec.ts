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

type MailpitMessage = { Subject: string; To: { Address: string }[] };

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
  await pay(page, "Visa - pays");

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
