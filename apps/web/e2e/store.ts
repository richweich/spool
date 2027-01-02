import { execFileSync } from "node:child_process";
import { randomUUID } from "node:crypto";
import path from "node:path";

import { expect, type APIRequestContext, type Page } from "@playwright/test";

/** What the end-to-end tests share: a new customer, the fake-payments check, and Mailpit. */

export const MAILPIT = process.env.E2E_MAILPIT_URL ?? "http://localhost:8025";
const REPO = path.resolve(__dirname, "../../..");

export async function expectFakePayments(request: APIRequestContext): Promise<void> {
  // Against a store taking real (sandbox) payments these tests would fail confusingly.
  const config = (await (await request.get("/api/payments/config")).json()) as { provider: string };
  expect(config.provider, "start the store with `make e2e-up` (fake payments)").toBe("fake");
}

export async function signUp(page: Page): Promise<string> {
  const email = `e2e-${randomUUID()}@example.com`;
  await page.goto("/signup");
  await page.getByLabel("Email").fill(email);
  await page.getByLabel("Password").fill("correct-horse-battery");
  await page.getByRole("button", { name: "Create account" }).click();
  await expect(page.getByRole("button", { name: "Log out" })).toBeVisible();
  return email;
}

/**
 * A new admin, signed in on `request`. Nobody becomes an admin through the API: like a person,
 * the test runs `store-api-make-admin` in the running store-api container.
 */
export async function signUpAdmin(request: APIRequestContext): Promise<void> {
  const email = `e2e-admin-${randomUUID()}@example.com`;
  const signup = await request.post("/api/auth/signup", {
    data: { email, password: "correct-horse-battery" },
  });
  expect(signup.status()).toBe(201);
  execFileSync(
    "docker",
    ["compose", "--env-file", ".env", "-f", "infra/compose/compose.yaml", "exec", "-T"]
      .concat(["store-api", "store-api-make-admin", email]),
    { cwd: REPO, stdio: "pipe" },
  );
}

export async function csrfHeaders(request: APIRequestContext): Promise<Record<string, string>> {
  const body = (await (await request.get("/api/auth/csrf")).json()) as { csrf_token: string };
  return { "X-CSRF-Token": body.csrf_token };
}

export type MailpitMessage = { ID: string; Subject: string; To: { Address: string }[] };

export async function emailsTo(
  request: APIRequestContext,
  address: string,
): Promise<MailpitMessage[]> {
  const response = await request.get(`${MAILPIT}/api/v1/search`, {
    params: { query: `to:"${address}"` },
  });
  expect(response.ok()).toBe(true);
  const body = (await response.json()) as { messages: MailpitMessage[] };
  return body.messages;
}

export async function plainText(request: APIRequestContext, message: MailpitMessage): Promise<string> {
  return (await request.get(`${MAILPIT}/view/${message.ID}.txt`)).text();
}
