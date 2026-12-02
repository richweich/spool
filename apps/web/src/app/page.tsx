import Image from "next/image";
import { Suspense } from "react";

import { CategoryGrid, CategoryGridSkeleton } from "@/components/category-grid";

export default function Home() {
  return (
    <>
      <section className="mx-auto grid w-full max-w-6xl items-center gap-12 px-4 pt-16 pb-12 sm:px-6 sm:pt-20 lg:grid-cols-[minmax(0,1fr)_auto]">
        <div className="flex flex-col gap-6">
          <h1 className="max-w-2xl font-display text-5xl font-semibold tracking-tight sm:text-6xl">
            For the miles in between.
          </h1>
          <p className="max-w-xl text-lg text-muted-foreground">
            Gifts, voice notes and little surprises for someone who lives far away. Send them to
            their door, or split one between two cities.
          </p>
        </div>
        <Image
          src="/brand/mark.svg"
          alt=""
          width={280}
          height={280}
          priority
          className="hidden lg:block"
        />
      </section>

      <section
        className="mx-auto flex w-full max-w-6xl flex-col gap-6 px-4 pb-20 sm:px-6"
        aria-labelledby="shop-heading"
      >
        <h2 id="shop-heading" className="font-display text-2xl font-semibold tracking-tight">
          Send something far away
        </h2>
        {/* Request-time data: the shell (hero, heading, skeleton) is prerendered at build. */}
        <Suspense fallback={<CategoryGridSkeleton />}>
          <CategoryGrid />
        </Suspense>
      </section>
    </>
  );
}
