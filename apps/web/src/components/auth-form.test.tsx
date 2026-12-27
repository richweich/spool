import { screen, within } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { AuthForm } from "@/components/auth-form";
import { apiError, fakeStoreApi, json } from "@/test/fake-store-api";
import { ALEX, renderPage, router } from "@/test/render";

vi.mock("next/navigation", () => ({ useRouter: () => router }));

const PASSWORD = "correct horse battery";
const signedOut = () => json({ user: null });

async function fillAndSubmit(
  user: ReturnType<typeof renderPage>["user"],
  submit: string,
  email = ALEX.email,
) {
  await user.type(screen.getByLabelText("Email"), email);
  await user.type(screen.getByLabelText("Password"), PASSWORD);
  await user.click(screen.getByRole("button", { name: submit }));
}

describe("AuthForm", () => {
  beforeEach(() => {
    router.push.mockClear();
    router.replace.mockClear();
  });

  it("logs in, updates the header and goes home", async () => {
    const server = fakeStoreApi({
      "GET /api/auth/session": signedOut,
      "POST /api/auth/login": () => json(ALEX),
    });
    const { user } = renderPage(<AuthForm mode="login" />);
    await fillAndSubmit(user, "Log in");

    expect(await within(screen.getByRole("banner")).findByText(ALEX.email)).toBeTruthy();
    expect(router.push).toHaveBeenCalledWith("/");
    expect(await server.to("/api/auth/login")[0]?.json()).toEqual({
      email: ALEX.email,
      password: PASSWORD,
    });
  });

  it("goes back to where the visitor came from, and keeps that when they switch forms", async () => {
    fakeStoreApi({
      "GET /api/auth/session": signedOut,
      "POST /api/auth/login": () => json(ALEX),
    });
    window.history.replaceState(null, "", "/login?next=%2Fcheckout");
    try {
      const { user } = renderPage(<AuthForm mode="login" />);
      const signup = screen.getByRole("link", { name: "Create an account" });
      expect(signup.getAttribute("href")).toBe("/signup?next=%2Fcheckout");

      await fillAndSubmit(user, "Log in");
      await within(screen.getByRole("banner")).findByText(ALEX.email);
      expect(router.push).toHaveBeenCalledWith("/checkout");
    } finally {
      window.history.replaceState(null, "", "/");
    }
  });

  it("shows the server's message on wrong credentials and stays put", async () => {
    fakeStoreApi({
      "GET /api/auth/session": signedOut,
      "POST /api/auth/login": () =>
        apiError(401, "invalid_credentials", "Wrong email or password."),
    });
    const { user } = renderPage(<AuthForm mode="login" />);
    await fillAndSubmit(user, "Log in");

    expect((await screen.findByRole("alert")).textContent).toBe("Wrong email or password.");
    expect(router.push).not.toHaveBeenCalled();
    expect(screen.getByRole("button", { name: "Log in" }).hasAttribute("disabled")).toBe(false);
  });

  it("clears the error as soon as a field is edited", async () => {
    fakeStoreApi({
      "GET /api/auth/session": signedOut,
      "POST /api/auth/login": () =>
        apiError(401, "invalid_credentials", "Wrong email or password."),
    });
    const { user } = renderPage(<AuthForm mode="login" />);
    await fillAndSubmit(user, "Log in");
    await screen.findByRole("alert");

    await user.type(screen.getByLabelText("Password"), "!");
    expect(screen.queryByRole("alert")).toBeNull();
    expect(screen.getByLabelText("Password").hasAttribute("aria-invalid")).toBe(false);
  });

  it("shows when an email is already taken on signup", async () => {
    fakeStoreApi({
      "GET /api/auth/session": signedOut,
      "POST /api/auth/signup": () =>
        apiError(409, "email_taken", "An account with this email already exists."),
    });
    const { user } = renderPage(<AuthForm mode="signup" />);
    await fillAndSubmit(user, "Create account");

    expect((await screen.findByRole("alert")).textContent).toBe(
      "An account with this email already exists.",
    );
  });

  it("passes on the rate limit message, which says when to retry", async () => {
    const message = "Too many attempts. Try again in 15 minutes.";
    fakeStoreApi({
      "GET /api/auth/session": signedOut,
      "POST /api/auth/login": () => apiError(429, "rate_limited", message),
    });
    const { user } = renderPage(<AuthForm mode="login" />);
    await fillAndSubmit(user, "Log in");

    expect((await screen.findByRole("alert")).textContent).toBe(message);
  });

  it("says so when the store can't be reached", async () => {
    fakeStoreApi({
      "GET /api/auth/session": signedOut,
      "POST /api/auth/login": () => Promise.reject(new TypeError("Failed to fetch")),
    });
    const { user } = renderPage(<AuthForm mode="login" />);
    await fillAndSubmit(user, "Log in");

    expect((await screen.findByRole("alert")).textContent).toMatch(/can't reach the store/i);
  });

  it("falls back to a generic message for errors not in the store's format", async () => {
    fakeStoreApi({
      "GET /api/auth/session": signedOut,
      // What a load balancer answers when store-api is down: HTML, not our JSON.
      "POST /api/auth/signup": () =>
        new Response("<html><body>502 Bad Gateway</body></html>", {
          status: 502,
          headers: { "Content-Type": "text/html" },
        }),
    });
    const { user } = renderPage(<AuthForm mode="signup" />);
    await fillAndSubmit(user, "Create account");

    expect((await screen.findByRole("alert")).textContent).toBe(
      "Something went wrong. Please try again.",
    );
  });

  it("sends someone who is already signed in home", async () => {
    fakeStoreApi({ "GET /api/auth/session": () => json({ user: ALEX }) });
    renderPage(<AuthForm mode="login" />);
    await within(screen.getByRole("banner")).findByText(ALEX.email);
    expect(router.replace).toHaveBeenCalledWith("/");
  });
});
