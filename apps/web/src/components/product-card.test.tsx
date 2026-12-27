import { render, screen } from "@testing-library/react";
import { describe, expect, it } from "vitest";

import { ProductCard } from "./product-card";

const LAMPS = {
  id: "0b6a7c1e-1d2f-4a3b-9c4d-5e6f7a8b9c0d",
  slug: "lumen-lamps",
  title: "Lumen lamps",
  category: "distance-lamps" as const,
  price_cents: 17900,
  is_pair: true,
  personalization: "none" as const,
  image: "/catalog/distance-lamps.svg",
  fulfillment: "ship" as const,
};

describe("ProductCard", () => {
  it("links to the product page with its title and price", () => {
    render(<ProductCard product={LAMPS} />);
    const link = screen.getByRole("link");
    expect(link.getAttribute("href")).toBe("/p/lumen-lamps");
    expect(screen.getByRole("heading", { name: "Lumen lamps" })).toBeTruthy();
    expect(screen.getByText("$179 · a pair")).toBeTruthy();
  });

  it("says nothing about pairs for single items", () => {
    render(<ProductCard product={{ ...LAMPS, is_pair: false, price_cents: 4250 }} />);
    expect(screen.getByText("$42.50")).toBeTruthy();
  });
});
