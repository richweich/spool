import type { Metadata } from "next";

import { ReviewQueue } from "@/components/admin/review-queue";

export const metadata: Metadata = { title: "Reviews" };

// Admin data belongs to the signed-in admin's session, so the browser loads it, like the cart.
export default function ReviewsPage() {
  return (
    <section className="mx-auto flex w-full max-w-6xl flex-col gap-8 px-4 py-12 sm:px-6 sm:py-16">
      <h1 className="font-display text-4xl font-semibold tracking-tight">Reviews</h1>
      <ReviewQueue />
    </section>
  );
}
