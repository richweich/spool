import { fileURLToPath } from "node:url";

import { defineConfig } from "vitest/config";

export default defineConfig({
  // Same alias as tsconfig.json; Vitest doesn't read tsconfig paths on its own.
  resolve: { alias: { "@": fileURLToPath(new URL("./src", import.meta.url)) } },
  test: {
    // happy-dom, not Node or jsdom: the client calls same-origin URLs ("/api/..."), which only
    // resolve against a page URL. Node's Request can't, and jsdom has no fetch or Request.
    environment: "happy-dom",
    environmentOptions: { happyDOM: { url: "http://localhost:3000/" } },
    include: ["src/**/*.test.{ts,tsx}"],
    setupFiles: ["./src/test/setup.ts"],
    restoreMocks: true,
    unstubGlobals: true,
  },
});
