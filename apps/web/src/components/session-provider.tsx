"use client";

import { createContext, useCallback, useContext, useEffect, useState } from "react";

import { api } from "@/lib/api/client";
import type { components } from "@/lib/api/schema";

export type User = components["schemas"]["Me"];
export type Session =
  | { status: "loading" }
  | { status: "signed-out" }
  | { status: "signed-in"; user: User };

const SessionContext = createContext<{
  session: Session;
  setUser: (user: User | null) => void;
} | null>(null);

// Who is signed in, asked once per page load from the browser (GET /api/auth/session through
// the proxy; always 200, so anonymous page views aren't counted as auth failures). Forms update it directly after login, signup and logout, so the header follows without
// another round trip. The session itself lives in store-api; this is only a view of it.
export function SessionProvider({ children }: { children: React.ReactNode }) {
  const [session, setSession] = useState<Session>({ status: "loading" });

  useEffect(() => {
    const controller = new AbortController();
    // A login that finishes first wins: don't overwrite it with an older answer.
    const settle = (next: Session) =>
      setSession((current) => (current.status === "loading" ? next : current));
    // Only an answer decides the state. If the store can't be asked (down, 5xx), stay "loading"
    // (the header shows neither): "signed out" would be a guess, and a wrong one for most users.
    api
      .GET("/api/auth/session", { signal: controller.signal })
      .then(({ data }) => {
        if (!data) return;
        settle(data.user ? { status: "signed-in", user: data.user } : { status: "signed-out" });
      })
      .catch(() => {});
    return () => controller.abort();
  }, []);

  const setUser = useCallback(
    (user: User | null) =>
      setSession(user ? { status: "signed-in", user } : { status: "signed-out" }),
    [],
  );

  return <SessionContext value={{ session, setUser }}>{children}</SessionContext>;
}

export function useSession() {
  const context = useContext(SessionContext);
  if (!context) throw new Error("useSession must be used inside <SessionProvider>");
  return context;
}
