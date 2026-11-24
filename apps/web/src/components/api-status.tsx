"use client";

import { useEffect, useState } from "react";

type Status = { state: "checking" } | { state: "up"; version: string } | { state: "down" };

// Runs in the browser on purpose: the request goes to /api/version on this origin, so it
// exercises the same Next.js rewrite to store-api that every real API call will use.
export function ApiStatus() {
  const [status, setStatus] = useState<Status>({ state: "checking" });

  useEffect(() => {
    const controller = new AbortController();
    fetch("/api/version", { signal: controller.signal })
      .then(async (response) => {
        if (!response.ok) throw new Error(`HTTP ${response.status}`);
        const body: { version: string } = await response.json();
        setStatus({ state: "up", version: body.version });
      })
      .catch(() => {
        if (!controller.signal.aborted) setStatus({ state: "down" });
      });
    return () => controller.abort();
  }, []);

  const [dot, label] =
    status.state === "up"
      ? ["bg-emerald-600 dark:bg-emerald-400", `Store API v${status.version}`]
      : status.state === "down"
        ? ["bg-destructive", "Store API unreachable"]
        : ["bg-muted-foreground animate-pulse", "Checking store API"];

  return (
    <p className="flex items-center gap-2 text-sm text-muted-foreground" role="status">
      <span aria-hidden className={`size-2 rounded-full ${dot}`} />
      {label}
    </p>
  );
}
