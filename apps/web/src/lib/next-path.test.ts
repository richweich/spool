import { describe, expect, it } from "vitest";

import { safeNextPath, withNext } from "@/lib/next-path";

describe("safeNextPath", () => {
  it("keeps paths on this site", () => {
    expect(safeNextPath("/checkout")).toBe("/checkout");
    expect(safeNextPath("/p/mug?x=1#top")).toBe("/p/mug?x=1#top");
  });

  it.each([null, undefined, "", "checkout", "https://evil.example/", "//evil.example", "/\\evil.example"])(
    "refuses %j",
    (value) => {
      expect(safeNextPath(value)).toBeNull();
    },
  );
});

describe("withNext", () => {
  it("adds the parameter only when there is somewhere to go back to", () => {
    expect(withNext("/login", "/checkout")).toBe("/login?next=%2Fcheckout");
    expect(withNext("/login", null)).toBe("/login");
  });
});
