import { expect, test, type APIRequestContext, type Browser, type Page } from "@playwright/test";

import { emailsTo, expectFakePayments, plainText, signUp, signUpAdmin } from "./store";

/**
 * PayGuard holds an order for review (S6): the card's money is held, not taken, and the
 * customer is told we're confirming it. An admin finds it in the queue (/admin/reviews) and
 * approves it (charged, confirmed, shipped) or rejects it (nothing charged, and the customer is
 * told, never why).
 *
 * The hold comes from a real rule of the running decision service: an account under a day
 * old paying $300 or more by card (`brand_new_account_big_order`).
 */

const PRODUCT = "/p/moonlight-orbs"; // $219 a pair, from the seeded catalog (store_api/catalog.py)
// The decision service, as compose publishes it: the test asks it what its blocklist copy holds.
const PAYGUARD = process.env.PAYGUARD_URL ?? "http://127.0.0.1:8100";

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

/** The same customer buys one more pair, $219 + $18, to the address they saved. */
async function orderAgain(page: Page): Promise<void> {
  await page.goto(PRODUCT);
  await page.getByRole("button", { name: "Add to cart" }).click();
  await expect(page.getByRole("link", { name: "Cart, 1 item" })).toBeVisible();
  await page.goto("/checkout");
  await page.getByLabel("Test card").selectOption({ label: "Visa - pays" });
  await page.getByRole("button", { name: "Place order · $237" }).click();
}

/** Whether PayGuard's copy of the blocklist blocks this hash (blocklist_sync.py, ADR-0031). */
async function payGuardBlocks(request: APIRequestContext, kind: string, hash: string): Promise<boolean> {
  const response = await request.get(`${PAYGUARD}/blocklist/${kind}/${hash}`);
  return ((await response.json()) as { blocked: boolean }).blocked;
}

/** A new admin, in a browser of their own, decides the customer's order from the queue. */
async function decide(
  browser: Browser,
  customer: string,
  number: string,
  decision: "Approve" | "Reject",
): Promise<Page> {
  const admin = await (await browser.newContext()).newPage();
  await signUpAdmin(admin);
  await admin.goto("/admin/reviews");
  await expect(admin.getByRole("banner").getByRole("link", { name: "Reviews" })).toBeVisible();
  await admin.getByRole("link", { name: new RegExp(customer) }).click();

  await expect(admin.getByRole("heading", { level: 1 })).toHaveText(`Order ${number}`);
  const why = admin.getByRole("region", { name: "Why it's held" });
  await expect(why).toContainText("Brand new account big order");
  await admin.getByLabel("Note").fill("e2e: checked the order");
  await admin.getByRole("button", { name: decision, exact: true }).click();
  await expect(admin.getByRole("region", { name: "Decision" })).toContainText(
    decision === "Approve" ? "Approved" : "Rejected",
  );
  return admin;
}

test("approving a held order charges it, confirms it and ships it", async ({
  page,
  request,
  browser,
}) => {
  const { email, order, number } = await placeHeldOrder(page);
  // Held: nothing confirmed, so nothing emailed (the worker would have sent it by now).
  await expect.poll(async () => (await emailsTo(request, email)).length).toBe(0);

  const admin = await decide(browser, email, number, "Approve");
  await expect(admin.getByRole("region", { name: "Decision" })).toContainText(
    "The order is paid: it ships.",
  );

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
  await admin.context().close();
});

test("rejecting a held order tells the customer nothing was charged, and not why", async ({
  page,
  request,
  browser,
}) => {
  const { email, order, number } = await placeHeldOrder(page);

  const admin = await decide(browser, email, number, "Reject");
  await expect(admin.getByRole("region", { name: "Decision" })).toContainText(
    "The order is canceled and the hold released.",
  );

  await expect
    .poll(async () => (await emailsTo(request, email)).map((m) => m.Subject), { timeout: 15_000 })
    .toEqual([`We couldn't confirm your Spool order ${number}`]);
  const [message] = await emailsTo(request, email);
  const text = await plainText(request, message!);
  expect(text).toContain("We weren't able to confirm this order, so we've canceled it.");
  expect(text).toContain("Nothing was charged. We've released the hold of $456.00 on your card.");
  expect(text.toLowerCase()).not.toMatch(/review|fraud|risk|reject|suspicious/);

  // The reject blocked the card and the account, as the form ticks them (ADR-0031).
  const decision = admin.getByRole("region", { name: "Decision" });
  await expect(decision).toContainText("Blocked:CardAccount");

  // Within seconds PayGuard's copy has it (outbox → relay → store.blocklist → blocklist-sync),
  // and the same customer's next payment is refused with the words of any bank decline.
  const blocklist = (await (await admin.request.get("/api/admin/blocklist")).json()) as {
    kind: string;
    order_id: string;
    value_hash: string;
  }[];
  const account = blocklist.find((entry) => entry.order_id === order && entry.kind === "user")!;
  await expect.poll(() => payGuardBlocks(request, "user", account.value_hash), { timeout: 15_000 }).toBe(true);
  await orderAgain(page);
  const payment = page.getByRole("form", { name: "Payment" });
  await expect(payment.getByRole("alert")).toHaveText("Your card was declined. Try another card.");

  await decision.getByRole("link", { name: "Blocklist" }).click();
  await expect(admin.getByRole("heading", { level: 1 })).toHaveText("Blocklist");
  const entries = admin.getByRole("listitem").filter({ hasText: number });
  await expect(entries).toHaveCount(2);
  const accountEntry = entries.filter({ hasText: "Account" });
  await expect(accountEntry).toContainText(email);
  await accountEntry.getByRole("button", { name: "Remove" }).click();
  await accountEntry.getByLabel("Why remove it?").fill("e2e: the customer called");
  await accountEntry.getByRole("button", { name: "Remove from blocklist" }).click();
  await expect(admin.getByRole("main").getByRole("status")).toContainText(`Removed: Account ${email}.`);
  await expect(entries).toHaveCount(1);

  // Off the list, the customer can pay again: the cart is still there (a new card each time).
  await expect.poll(() => payGuardBlocks(request, "user", account.value_hash), { timeout: 15_000 }).toBe(false);
  await page.getByLabel("Test card").selectOption({ label: "Visa - pays" });
  await page.getByRole("button", { name: "Place order · $237" }).click();
  await expect(page.getByRole("main").getByRole("status").getByRole("heading")).toHaveText(
    "Thank you, your order is placed.",
  );
  await admin.context().close();
});
