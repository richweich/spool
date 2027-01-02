import { screen, within } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";

import { fakeStoreApi, json } from "@/test/fake-store-api";
import { ALEX, renderPage, router } from "@/test/render";

vi.mock("next/navigation", () => ({ useRouter: () => router }));

const header = () => within(screen.getByRole("banner"));

describe("UserMenu", () => {
  it("offers log in and sign up when signed out", async () => {
    fakeStoreApi({
      "GET /api/auth/session": () => json({ user: null }),
    });
    renderPage();
    expect((await header().findByRole("link", { name: "Log in" })).getAttribute("href")).toBe(
      "/login",
    );
    expect(header().getByRole("link", { name: "Sign up" }).getAttribute("href")).toBe("/signup");
  });

  it("shows who is signed in", async () => {
    fakeStoreApi({ "GET /api/auth/session": () => json({ user: ALEX }) });
    renderPage();
    expect(await header().findByText(ALEX.email)).toBeTruthy();
    expect(header().getByText("Signed in as")).toBeTruthy();
  });

  it("links admins, and only admins, to the reviews and the blocklist", async () => {
    fakeStoreApi({ "GET /api/auth/session": () => json({ user: { ...ALEX, role: "admin" } }) });
    const { unmount } = renderPage();
    const reviews = await header().findByRole("link", { name: "Reviews" });
    expect(reviews.getAttribute("href")).toBe("/admin/reviews");
    expect(header().getByRole("link", { name: "Blocklist" }).getAttribute("href")).toBe("/admin/blocklist");
    unmount();

    fakeStoreApi({ "GET /api/auth/session": () => json({ user: ALEX }) });
    renderPage();
    expect(await header().findByText(ALEX.email)).toBeTruthy();
    expect(header().queryByRole("link", { name: "Reviews" })).toBeNull();
    expect(header().queryByRole("link", { name: "Blocklist" })).toBeNull();
  });

  it("logs out with the session's CSRF token and goes back to the signed-out menu", async () => {
    const server = fakeStoreApi({
      "GET /api/auth/session": () => json({ user: ALEX }),
      "GET /api/auth/csrf": () => json({ csrf_token: "the-token" }),
      "POST /api/auth/logout": () => new Response(null, { status: 204 }),
    });
    const { user } = renderPage();
    await user.click(await header().findByRole("button", { name: "Log out" }));

    expect(await header().findByRole("link", { name: "Log in" })).toBeTruthy();
    expect(header().queryByText(ALEX.email)).toBeNull();
    expect(server.to("/api/auth/logout")[0]?.headers.get("X-CSRF-Token")).toBe("the-token");
  });

  it("claims neither state when the session can't be checked", async () => {
    const server = fakeStoreApi({
      "GET /api/auth/session": () => Promise.reject(new TypeError("Failed to fetch")),
    });
    renderPage();
    await vi.waitFor(() => expect(server.to("/api/auth/session")).toHaveLength(1));
    expect(header().queryByRole("link", { name: "Log in" })).toBeNull();
    expect(header().queryByRole("button", { name: "Log out" })).toBeNull();
  });

  it("stays signed in when the store can't be reached", async () => {
    fakeStoreApi({
      "GET /api/auth/session": () => json({ user: ALEX }),
      "GET /api/auth/csrf": () => json({ csrf_token: "the-token" }),
      "POST /api/auth/logout": () => Promise.reject(new TypeError("Failed to fetch")),
    });
    const { user } = renderPage();
    const logout = await header().findByRole("button", { name: "Log out" });
    await user.click(logout);

    expect(header().getByText(ALEX.email)).toBeTruthy();
    expect(logout.hasAttribute("disabled")).toBe(false); // can try again
  });
});
