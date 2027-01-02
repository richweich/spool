"use client";

import Link from "next/link";
import { useState } from "react";

import { useSession } from "@/components/session-provider";
import { Button } from "@/components/ui/button";
import { api } from "@/lib/api/client";

export function UserMenu() {
  const { session, setUser } = useSession();
  const [loggingOut, setLoggingOut] = useState(false);

  if (session.status === "loading") {
    // Same height as the buttons, so the header doesn't jump when the answer arrives.
    return <div className="h-8" aria-hidden />;
  }

  if (session.status === "signed-out") {
    return (
      <nav className="flex items-center gap-2" aria-label="Account">
        <Button asChild variant="ghost" size="sm">
          <Link href="/login">Log in</Link>
        </Button>
        <Button asChild size="sm">
          <Link href="/signup">Sign up</Link>
        </Button>
      </nav>
    );
  }

  async function logout() {
    setLoggingOut(true);
    try {
      const { response } = await api.POST("/api/auth/logout");
      // 401: the session had already ended on the server. Either way we're signed out.
      if (response.ok || response.status === 401) setUser(null);
    } catch {
      // Store unreachable: stay signed in on screen, since the session may still be valid.
    } finally {
      setLoggingOut(false);
    }
  }

  return (
    <nav className="flex min-w-0 items-center gap-3" aria-label="Account">
      {session.user.role === "admin" && (
        <>
          <Button asChild variant="ghost" size="sm">
            <Link href="/admin/reviews">Reviews</Link>
          </Button>
          <Button asChild variant="ghost" size="sm" className="hidden sm:inline-flex">
            <Link href="/admin/blocklist">Blocklist</Link>
          </Button>
        </>
      )}
      {/* On a phone an admin's links leave no room for the email: it would show as "e…". */}
      <p
        className={
          session.user.role === "admin"
            ? "hidden min-w-0 truncate text-sm text-muted-foreground sm:block"
            : "min-w-0 truncate text-sm text-muted-foreground"
        }
      >
        <span className="hidden sm:inline">Signed in as </span>
        <span className="font-medium text-foreground">{session.user.email}</span>
      </p>
      <Button variant="outline" size="sm" onClick={logout} disabled={loggingOut}>
        Log out
      </Button>
    </nav>
  );
}
