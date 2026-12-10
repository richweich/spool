import { render } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { vi } from "vitest";

import { CartBadge } from "@/components/cart-badge";
import { CartProvider } from "@/components/cart-provider";
import { SessionProvider } from "@/components/session-provider";
import { UserMenu } from "@/components/user-menu";

export const ALEX = {
  id: "3f1c9a52-7d4e-4b8a-9c21-5e6f7a8b9c0d",
  email: "alex@example.com",
  role: "customer",
};

/** The Next.js router as components see it; vi.mock("next/navigation") hands this out. */
export const router = { push: vi.fn(), replace: vi.fn(), refresh: vi.fn() };

/** `ui` on a page the way the app renders it: inside the session and cart, under the header. */
export function renderPage(ui?: React.ReactNode) {
  const user = userEvent.setup();
  const result = render(
    <SessionProvider>
      <CartProvider>
        <header>
          <UserMenu />
          <CartBadge />
        </header>
        <main>{ui}</main>
      </CartProvider>
    </SessionProvider>,
  );
  return { user, ...result };
}
