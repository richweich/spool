import { screen, within } from "@testing-library/react";
import { describe, expect, it } from "vitest";

import { type BlockedEntry, Blocklist, describe as describeEntry } from "@/components/admin/blocklist";
import { apiError, fakeStoreApi, json } from "@/test/fake-store-api";
import { renderPage } from "@/test/render";

const ADMIN = { id: "a0000000-0000-4000-8000-000000000001", email: "admin@example.com", role: "admin" };
const ORDER = "afd63024-5444-4961-b358-7c521bea0260";
const BASE = {
  value_hash: "ab".repeat(32),
  order_id: ORDER,
  customer_email: "lee@example.com",
  added_by: ADMIN.email,
  added_at: "2027-01-08T15:00:00Z",
  note: "Stolen card: the bank confirmed it",
  card: null,
  place: null,
  browser: null,
};
const CARD: BlockedEntry = {
  ...BASE,
  id: "b0000000-0000-4000-8000-000000000001",
  kind: "card",
  card: { brand: "visa", country: "US", funding: "credit" },
};
const DEVICE: BlockedEntry = { ...BASE, id: "b0000000-0000-4000-8000-000000000002", kind: "device", browser: "Chrome" };
const REMOVAL = `/api/admin/blocklist/${DEVICE.id}/removal`;

function serve(entries: () => Response, removal?: () => Response) {
  return fakeStoreApi({
    "GET /api/auth/session": () => json({ user: ADMIN }),
    "GET /api/auth/csrf": () => json({ csrf_token: "token" }),
    "GET /api/admin/blocklist": entries,
    ...(removal && { [`POST ${REMOVAL}`]: removal }),
  });
}

describe("Blocklist", () => {
  it("says what each entry is and where it came from", async () => {
    serve(() => json([CARD, DEVICE]));
    renderPage(<Blocklist />);

    const [card] = await screen.findAllByRole("listitem");
    expect(within(card!).getByText("Visa · credit · from US")).toBeTruthy();
    expect(within(card!).getByRole("link", { name: "afd63024" }).getAttribute("href")).toBe(`/admin/reviews/${ORDER}`);
    expect(within(card!).getByText(/by lee@example\.com/)).toBeTruthy();
    expect(within(card!).getByText("Blocked by admin@example.com on Jan 8, 3:00 PM UTC")).toBeTruthy();
    expect(within(card!).getByText("“Stolen card: the bank confirmed it”")).toBeTruthy();
    expect(screen.getByText("2 blocked. PayGuard refuses these at checkout, whatever else it sees.")).toBeTruthy();
  });

  it("names each kind the way a reviewer would", () => {
    expect(describeEntry(DEVICE)).toBe("A Chrome browser");
    expect(describeEntry({ ...DEVICE, browser: "Other" })).toBe("A device");
    expect(describeEntry({ ...BASE, id: "x", kind: "address", place: "Berlin, DE" })).toBe("Berlin, DE");
    expect(describeEntry({ ...BASE, id: "x", kind: "user" })).toBe("lee@example.com");
  });

  it("removes an entry with a note, then shows the list as it is now", async () => {
    const server = serve(() => json([CARD, DEVICE]), () => new Response(null, { status: 204 }));
    const { user } = renderPage(<Blocklist />);
    const device = (await screen.findAllByRole("listitem"))[1]!;
    await user.click(within(device).getByRole("button", { name: "Remove" }));
    await user.click(within(device).getByRole("button", { name: "Remove from blocklist" }));
    expect(within(device).getByRole("alert").textContent).toMatch(/Write a note first/);
    expect(server.to(REMOVAL)).toEqual([]);

    await user.type(within(device).getByLabelText("Why remove it?"), "Shared family laptop");
    server.routes["GET /api/admin/blocklist"] = () => json([CARD]);
    await user.click(within(device).getByRole("button", { name: "Remove from blocklist" }));

    expect((await screen.findByRole("status")).textContent).toBe(
      "Removed: Device A Chrome browser. PayGuard lets it through again within seconds.",
    );
    expect(await server.to(REMOVAL)[0]?.json()).toEqual({ note: "Shared family laptop" });
    expect(screen.getAllByRole("listitem")).toHaveLength(1);
  });

  it("says when someone else removed it first", async () => {
    serve(() => json([DEVICE]), () => apiError(409, "block_removed", "Someone removed this entry already."));
    const { user } = renderPage(<Blocklist />);
    await user.click(await screen.findByRole("button", { name: "Remove" }));
    await user.type(screen.getByLabelText("Why remove it?"), "Shared family laptop");
    await user.click(screen.getByRole("button", { name: "Remove from blocklist" }));
    expect((await screen.findByRole("status")).textContent).toBe("Someone removed Device A Chrome browser already.");
  });

  it("says when nothing is blocked", async () => {
    serve(() => json([]));
    renderPage(<Blocklist />);
    expect(await screen.findByText(/Nothing is blocked\./)).toBeTruthy();
  });

  it("asks a customer to leave", async () => {
    serve(() => apiError(403, "forbidden", "Admins only."));
    renderPage(<Blocklist />);
    expect(await screen.findByText(/admins/i)).toBeTruthy();
  });
});
