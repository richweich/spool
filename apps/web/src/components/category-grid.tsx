import Image from "next/image";
import Link from "next/link";

import { getCategories } from "@/lib/api/server";

export async function CategoryGrid() {
  const categories = await getCategories();
  return (
    <ul className="grid grid-cols-1 gap-4 sm:grid-cols-2 sm:gap-6 lg:grid-cols-3">
      {categories.map((category) => (
        <li key={category.slug}>
          <Link
            href={`/c/${category.slug}`}
            className="group flex h-full items-center gap-4 rounded-xl border bg-card p-4 transition-shadow hover:shadow-md focus-visible:ring-[3px] focus-visible:ring-ring/50 focus-visible:outline-none"
          >
            <div className="w-28 shrink-0 rounded-lg bg-muted">
              <Image src={`/catalog/${category.slug}.svg`} alt="" width={240} height={180} />
            </div>
            <div className="flex min-w-0 flex-col gap-1">
              <h3 className="font-display text-lg font-semibold group-hover:underline group-hover:underline-offset-4">
                {category.title}
              </h3>
              <p className="text-sm text-muted-foreground">{category.blurb}</p>
            </div>
          </Link>
        </li>
      ))}
    </ul>
  );
}

export function CategoryGridSkeleton() {
  return (
    <ul className="grid grid-cols-1 gap-4 sm:grid-cols-2 sm:gap-6 lg:grid-cols-3" aria-hidden>
      {Array.from({ length: 6 }, (_, i) => (
        <li key={i} className="flex items-center gap-4 rounded-xl border bg-card p-4">
          <div className="aspect-[4/3] w-28 shrink-0 animate-pulse rounded-lg bg-muted" />
          <div className="flex flex-1 flex-col gap-2">
            <div className="h-5 w-1/2 animate-pulse rounded bg-muted" />
            <div className="h-4 w-full animate-pulse rounded bg-muted" />
          </div>
        </li>
      ))}
    </ul>
  );
}
