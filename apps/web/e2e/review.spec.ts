import { expect, test, type APIRequestContext, type Page } from "@playwright/test";

import { csrfHeaders, emailsTo, expectFakePayments, plainText, signUp, signUpAdmin } from "./store";

/**
 * PayGuard holds an order for review (S6): the card's money is held, not taken, and the
 * customer is told we're confirming it. An admin then approves it (charged, confirmed,
 * shipped) or rejects it (nothing charged, and the customer is told, never why).
 *
 * The hold comes from a real rule of the running decision service: an account under a day
 * old paying $300 or more by card (`brand_new_account_big_order`).
 */

const PRODUCT = "/p/moonlight-orbs"; // $219 a pair, from the seeded catalog (store_api/catalog.py)

test.beforeAll(async ({ request }) => expectFakePayments(request));

/** A new customer buys two pairs for $456, and PayGuard holds the order. Its ID and number. */
async function placeHeldOrder(page: Page): Promise<{ email: string; order: string; number: string }> {
  const email = await signUp(page);
  await page.goto(PRODUCT);
  await page.getByRole("button", { name: "Add to cart" }).click();
  await expect(page.getByRole("link", { name: "Cart, 1 item" })).toBeVisible();
  await page.getByRole("button", { name: "Add to cart" }).click();
  await expect(page.getByRole("link", { name: "Cart, 2 items" })).toBeVisible();

  await page.goto("/checkout");
  await page.getByLabel("Full name").fill("Robin Weber");
  await page.getByLabel("Address", { exact: true }).fill("Torstrasse 12");
  await page.getByLabel("City").fill("Berlin");
  await page.getByLabel("Postal code").fill("10119");
  await page.getByLabel("Country").selectOption({ label: "Germany" });
  await page.getByRole("button", { name: "Save address" }).click();
  // 2 x $219 + $18 shipping to Europe.
  const placeOrder = page.getByRole("button", { name: "Place order · $456" });
  await expect(placeOrder).toBeEnabled();

  const checkout = page.waitForResponse("**/api/cart/checkout");
  await page.getByLabel("Test card").selectOption({ label: "Visa - pays" });
  await placeOrder.click();
  const order = ((await (await checkout).json()) as { id: string }).id;

  const placed = page.getByRole("main").getByRole("status");
  await expect(placed.getByRole("heading")).toHaveText("Thanks, we're confirming your order.");
  await expect(placed).toContainText(
    "We've placed a hold of $456 on your card and will charge it once your order is confirmed.",
  );
  await expect(page.getByRole("link", { name: "Cart, 0 items" })).toBeVisible();
  const number = (await placed.locator(".font-mono").textContent()) ?? "";
  expect(number).toMatch(/^[0-9a-f]{8}$/);
  return { email, order, number };
}

async function decide(
  admin: APIRequestContext,
  order: string,
  decision: "approve" | "reject",
): Promise<string> {
  const response = await admin.post(`/api/admin/reviews/${order}/decision`, {
    data: { decision, note: "e2e" },
    headers: await csrfHeaders(admin),
  });
  expect(response.status()).toBe(200);
  return ((await response.json()) as { order_status: string }).order_status;
}

test("approving a held order charges it, confirms it and ships it", async ({
  page,
  request,
  playwright,
}) => {
  const { email, order, number } = await placeHeldOrder(page);
  // Held: nothing confirmed, so nothing emailed (the worker would have sent it by now).
  await expect.poll(async () => (await emailsTo(request, email)).length).toBe(0);

  const admin = await playwright.request.newContext({ baseURL: test.info().project.use.baseURL });
  await signUpAdmin(admin);
  expect(await decide(admin, order, "approve")).toBe("paid");

  await expect
    .poll(async () => (await emailsTo(request, email)).map((m) => m.Subject), { timeout: 15_000 })
    .toEqual([`Your Spool order ${number} is confirmed`]);
  await expect
    .poll(async () => {
      const detail = (await (await page.request.get(`/api/orders/${order}`)).json()) as {
        shipments: { status: string }[];
      };
      return detail.shipments.map((shipment) => shipment.status);
    })
    .toEqual(["processing"]);
  await admin.dispose();
});

test("rejecting a held order tells the customer nothing was charged, and not why", async ({
  page,
  request,
  playwright,
}) => {
  const { email, order, number } = await placeHeldOrder(page);

  const admin = await playwright.request.newContext({ baseURL: test.info().project.use.baseURL });
  await signUpAdmin(admin);
  expect(await decide(admin, order, "reject")).toBe("canceled");

  await expect
    .poll(async () => (await emailsTo(request, email)).map((m) => m.Subject), { timeout: 15_000 })
    .toEqual([`We couldn't confirm your Spool order ${number}`]);
  const [message] = await emailsTo(request, email);
  const text = await plainText(request, message!);
  expect(text).toContain("We weren't able to confirm this order, so we've canceled it.");
  expect(text).toContain("Nothing was charged. We've released the hold of $456.00 on your card.");
  expect(text.toLowerCase()).not.toMatch(/review|fraud|risk|reject|suspicious/);
  await admin.dispose();
});
