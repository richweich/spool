import { defineConfig, devices } from "@playwright/test";

/**
 * End-to-end tests against the running store: `make up PROFILE=store`, then `make e2e`.
 *
 * They drive a real browser through the real stack (web, store-api, store-worker, Postgres,
 * Mailpit) with the fake payment provider, so they are deterministic and need no Stripe keys
 * (ADR-0014). Every test signs up its own customer, so tests never share state and the same
 * database can be reused between runs.
 */
export default defineConfig({
  testDir: "./e2e",
  fullyParallel: true,
  forbidOnly: !!process.env.CI,
  // No retries: a test that passes on the second try is flaky, and flaky tests get fixed.
  retries: 0,
  failOnFlakyTests: true,
  reporter: process.env.CI ? [["list"], ["html", { open: "never" }]] : "list",
  use: {
    baseURL: process.env.E2E_BASE_URL ?? "http://localhost:3000",
    // A failed run keeps its trace (every step, DOM, network): `pnpm exec playwright show-trace`.
    trace: "retain-on-failure",
    screenshot: "only-on-failure",
  },
  projects: [{ name: "chromium", use: { ...devices["Desktop Chrome"] } }],
});
