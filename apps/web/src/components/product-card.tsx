import Image from "next/image";
import Link from "next/link";

import type { ProductSummary } from "@/lib/api/server";
import { formatPrice } from "@/lib/money";

export function ProductCard({ product }: { product: ProductSummary }) {
  return (
    <Link
      href={`/p/${product.slug}`}
      className="group flex flex-col overflow-hidden rounded-xl border bg-card transition-shadow hover:shadow-md focus-visible:ring-[3px] focus-visible:ring-ring/50 focus-visible:outline-none"
    >
      <div className="bg-muted">
        <Image src={product.image} alt="" width={240} height={180} className="h-auto w-full" />
      </div>
      <div className="flex flex-1 flex-col gap-1 p-4">
        <h3 className="font-medium group-hover:underline group-hover:underline-offset-4">
          {product.title}
        </h3>
        <p className="text-sm text-muted-foreground">
          {formatPrice(product.price_cents)}
          {product.is_pair && " · a pair"}
        </p>
      </div>
    </Link>
  );
}

export function ProductGridSkeleton({ count = 4 }: { count?: number }) {
  return (
    <div className="grid grid-cols-2 gap-4 sm:gap-6 lg:grid-cols-4" aria-hidden>
      {Array.from({ length: count }, (_, i) => (
        <div key={i} className="overflow-hidden rounded-xl border bg-card">
          <div className="aspect-[4/3] animate-pulse bg-muted" />
          <div className="flex flex-col gap-2 p-4">
            <div className="h-4 w-3/4 animate-pulse rounded bg-muted" />
            <div className="h-4 w-1/3 animate-pulse rounded bg-muted" />
          </div>
        </div>
      ))}
    </div>
  );
}
