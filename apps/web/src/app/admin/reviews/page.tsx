import type { Metadata } from "next";
import Link from "next/link";

import { ReviewQueue } from "@/components/admin/review-queue";

export const metadata: Metadata = { title: "Reviews" };

// Admin data belongs to the signed-in admin's session, so the browser loads it, like the cart.
export default function ReviewsPage() {
  return (
    <section className="mx-auto flex w-full max-w-6xl flex-col gap-8 px-4 py-12 sm:px-6 sm:py-16">
      <div className="flex items-baseline justify-between gap-4">
        <h1 className="font-display text-4xl font-semibold tracking-tight">Reviews</h1>
        {/* The header links to it from sm up; a phone's header has room for Reviews only. */}
        <Link
          href="/admin/blocklist"
          className="text-sm text-muted-foreground underline underline-offset-4 hover:text-foreground sm:hidden"
        >
          Blocklist
        </Link>
      </div>
      <ReviewQueue />
    </section>
  );
}
