import { describe, expect, it } from "vitest";

import { formatPrice } from "./money";

describe("formatPrice", () => {
  it("drops the cents on whole dollars", () => {
    expect(formatPrice(4200)).toBe("$42");
    expect(formatPrice(21900)).toBe("$219");
  });

  it("keeps the cents otherwise", () => {
    expect(formatPrice(4250)).toBe("$42.50");
    expect(formatPrice(5)).toBe("$0.05");
  });

  it("groups thousands", () => {
    expect(formatPrice(123456)).toBe("$1,234.56");
  });
});
