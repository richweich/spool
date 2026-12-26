import { defineConfig, globalIgnores } from "eslint/config";
import nextVitals from "eslint-config-next/core-web-vitals";
import nextTs from "eslint-config-next/typescript";

// ADR-0003: Next.js renders UI only. Database access, payments and business logic live in
// store-api, so every order goes through the same risk check and writes the same events.
const ADR_0003 = "apps/web is frontend-only (ADR-0003): call store-api through `@/lib/api/client`.";
const SERVER_ONLY_PACKAGES = [
  // Database and cache clients
  "pg", "postgres", "mysql2", "better-sqlite3", "mongodb", "mongoose",
  "@prisma/client", "drizzle-orm", "kysely", "knex", "typeorm", "sequelize",
  "redis", "ioredis",
  // Stripe's server SDK (secret key). The browser SDKs, @stripe/stripe-js and
  // @stripe/react-stripe-js, stay allowed: the Payment Element needs them.
  "stripe",
];

const eslintConfig = defineConfig([
  ...nextVitals,
  ...nextTs,
  {
    rules: {
      "no-restricted-imports": [
        "error",
        {
          paths: SERVER_ONLY_PACKAGES.map((name) => ({ name, message: ADR_0003 })),
          patterns: [
            {
              group: SERVER_ONLY_PACKAGES.map((name) => `${name}/*`),
              message: ADR_0003,
            },
          ],
        },
      ],
      // Server actions are business logic running in Next.js; forms post to store-api instead.
      "no-restricted-syntax": [
        "error",
        {
          selector: "ExpressionStatement[directive='use server']",
          message: ADR_0003,
        },
      ],
    },
  },
  // Override default ignores of eslint-config-next.
  globalIgnores([
    // Default ignores of eslint-config-next:
    ".next/**",
    "out/**",
    "build/**",
    "next-env.d.ts",
    // Playwright's output (make e2e).
    "test-results/**",
    "playwright-report/**",
  ]),
]);

export default eslintConfig;
