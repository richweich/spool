import type { Metadata } from "next";

import { Blocklist } from "@/components/admin/blocklist";

export const metadata: Metadata = { title: "Blocklist" };

// Admin data belongs to the signed-in admin's session, so the browser loads it, like the cart.
export default function BlocklistPage() {
  return (
    <section className="mx-auto flex w-full max-w-4xl flex-col gap-8 px-4 py-12 sm:px-6 sm:py-16">
      <h1 className="font-display text-4xl font-semibold tracking-tight">Blocklist</h1>
      <Blocklist />
    </section>
  );
}
