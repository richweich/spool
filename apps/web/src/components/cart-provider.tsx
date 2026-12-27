"use client";

import { createContext, useCallback, useContext, useEffect, useState } from "react";

import { useSession } from "@/components/session-provider";
import { api } from "@/lib/api/client";
import { errorMessage, UNREACHABLE } from "@/lib/api/errors";
import type { components } from "@/lib/api/schema";

export type Cart = components["schemas"]["CartOut"];
export type CartLine = components["schemas"]["CartLine"];
export type CartState = { status: "loading" } | { status: "ready"; cart: Cart } | { status: "error" };

/** Mirrors MAX_LINE_QUANTITY in store-api's cart_api.py; the server enforces it either way. */
export const MAX_LINE_QUANTITY = 10;

type Result = { data?: Cart; error?: unknown; response: Response };

async function fetchCart(signal?: AbortSignal): Promise<CartState> {
  try {
    const { data } = await api.GET("/api/cart", { signal });
    return data ? { status: "ready", cart: data } : { status: "error" };
  } catch {
    return { status: "error" };
  }
}

const CartContext = createContext<{
  state: CartState;
  /** About the whole cart rather than one line: its order turned out paid, so the store closed
   * it instead of making the change. Cleared by the next change that goes through. */
  notice: string | null;
  /** Each returns null on success, or the message to show. */
  add: (productId: string, engraving?: string) => Promise<string | null>;
  setQuantity: (lineId: string, quantity: number) => Promise<string | null>;
  remove: (lineId: string) => Promise<string | null>;
  applyPromo: (code: string) => Promise<string | null>;
  removePromo: () => Promise<string | null>;
  /** Fetch the cart again, after something else changed it (an order was paid). */
  reload: () => Promise<void>;
} | null>(null);

// The cart, as a view of store-api's: every change answers with the whole cart, which replaces
// this one, so the header badge and the cart page never disagree. Loaded once per page load and
// again when the signed-in user changes, since logging in or out switches whose cart it is.
export function CartProvider({ children }: { children: React.ReactNode }) {
  const { session } = useSession();
  const userId = session.status === "signed-in" ? session.user.id : null;
  const [state, setState] = useState<CartState>({ status: "loading" });
  const [notice, setNotice] = useState<string | null>(null);

  useEffect(() => {
    const controller = new AbortController();
    void fetchCart(controller.signal).then((next) => {
      if (!controller.signal.aborted) setState(next);
    });
    return () => controller.abort();
  }, [userId]);

  const apply = useCallback(
    async (call: () => Promise<Result>): Promise<string | null> => {
      try {
        const { data, error, response } = await call();
        if (data) {
          setState({ status: "ready", cart: data });
          setNotice(null);
          return null;
        }
        // A line or product that is gone (removed in another tab): show the cart as it is now.
        if (response.status === 404) setState(await fetchCart());
        // The cart's order turned out paid, so the store closed the cart (ADR-0017): show the
        // new, empty one, and say why, above it (the line that was changed is gone).
        if ((error as { error?: { code?: string } } | undefined)?.error?.code === "order_paid") {
          setState(await fetchCart());
          setNotice(errorMessage(error));
        }
        return errorMessage(error);
      } catch {
        return UNREACHABLE;
      }
    },
    [],
  );

  const add = useCallback(
    (productId: string, engraving?: string) =>
      apply(() =>
        api.POST("/api/cart/items", {
          body: { product_id: productId, quantity: 1, engraving: engraving || null },
        }),
      ),
    [apply],
  );
  const setQuantity = useCallback(
    (lineId: string, quantity: number) =>
      apply(
        () =>
          api.PATCH("/api/cart/items/{item_id}", {
            params: { path: { item_id: lineId } },
            body: { quantity },
          }),
      ),
    [apply],
  );
  const remove = useCallback(
    (lineId: string) =>
      apply(() =>
        api.DELETE("/api/cart/items/{item_id}", { params: { path: { item_id: lineId } } }),
      ),
    [apply],
  );

  const applyPromo = useCallback(
    (code: string) => apply(() => api.PUT("/api/cart/promo", { body: { code } })),
    [apply],
  );
  const removePromo = useCallback(() => apply(() => api.DELETE("/api/cart/promo")), [apply]);
  const reload = useCallback(async () => setState(await fetchCart()), []);

  return (
    <CartContext
      value={{ state, notice, add, setQuantity, remove, applyPromo, removePromo, reload }}
    >
      {children}
    </CartContext>
  );
}

export function useCart() {
  const context = useContext(CartContext);
  if (!context) throw new Error("useCart must be used inside <CartProvider>");
  return context;
}
