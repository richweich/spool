"use client";

import { Button } from "@/components/ui/button";

// Rendered when a server component throws, e.g. store-api is down while loading the catalog.
export default function Error({ reset }: { error: Error & { digest?: string }; reset: () => void }) {
  return (
    <section className="mx-auto flex w-full max-w-xl flex-1 flex-col items-start justify-center gap-4 px-4 py-20">
      <h1 className="font-display text-4xl font-semibold tracking-tight">
        The shop didn&apos;t load
      </h1>
      <p className="text-muted-foreground">
        Something went wrong on our side. Give it a moment and try again.
      </p>
      <Button onClick={reset}>Try again</Button>
    </section>
  );
}
