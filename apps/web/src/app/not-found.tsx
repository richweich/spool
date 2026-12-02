import Link from "next/link";

import { Button } from "@/components/ui/button";

export default function NotFound() {
  return (
    <section className="mx-auto flex w-full max-w-xl flex-1 flex-col items-start justify-center gap-4 px-4 py-20">
      <h1 className="font-display text-4xl font-semibold tracking-tight">Lost in the post</h1>
      <p className="text-muted-foreground">We couldn&apos;t find that page. It may have moved.</p>
      <Button asChild>
        <Link href="/">Back to the shop</Link>
      </Button>
    </section>
  );
}
