import { screen, within } from "@testing-library/react";
import { describe, expect, it } from "vitest";

import { GiftCardBalance } from "@/components/gift-card-balance";
import { apiError, fakeStoreApi, json } from "@/test/fake-store-api";
import { renderPage } from "@/test/render";

const URL = "/api/gift-cards/balance";

async function check(answer: () => Response, code = " SPOOL-7K3M-Q9TX-2BHV-W4PC ") {
  const server = fakeStoreApi({
    "GET /api/auth/session": () => json({ user: null }),
    [`POST ${URL}`]: answer,
  });
  const { user } = renderPage(<GiftCardBalance />);
  await user.type(screen.getByLabelText("Gift card code"), code);
  await user.click(screen.getByRole("button", { name: "Check balance" }));
  return { server, user };
}

describe("GiftCardBalance", () => {
  it("shows what the card is worth, until another code is typed", async () => {
    const { server, user } = await check(() =>
      json({ code_last4: "W4PC", balance_cents: 2250, held_cents: 0 }),
    );

    expect(await screen.findByText("$22.50")).toBeTruthy();
    expect(screen.getByText("Card ending in W4PC")).toBeTruthy();
    expect(screen.queryByText(/is held for an order/)).toBeNull();
    expect(await server.to(URL)[0]?.json()).toEqual({ code: "SPOOL-7K3M-Q9TX-2BHV-W4PC" });

    await user.type(screen.getByLabelText("Gift card code"), "X");
    expect(screen.queryByText("$22.50")).toBeNull();
  });

  it("explains money that an unpaid order holds", async () => {
    await check(() => json({ code_last4: "W4PC", balance_cents: 0, held_cents: 5000 }));
    const answer = within(screen.getByRole("status"));
    expect(await answer.findByText("$0")).toBeTruthy();
    expect(answer.getByText(/Another \$50 is held for an order that isn't paid yet/)).toBeTruthy();
  });

  it("shows the store's answer to a wrong code", async () => {
    await check(() => apiError(400, "gift_card_invalid", "That gift card code isn't valid."));
    expect((await screen.findByRole("alert")).textContent).toBe("That gift card code isn't valid.");
  });
});
