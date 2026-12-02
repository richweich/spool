import Link from "next/link";
import { notFound } from "next/navigation";
import { Suspense } from "react";

import { ProductCard, ProductGridSkeleton } from "@/components/product-card";
import { getCategories, getProducts } from "@/lib/api/server";

type Props = PageProps<"/c/[category]">;

export default function CategoryPage({ params }: Props) {
  return (
    <section className="mx-auto flex w-full max-w-6xl flex-col gap-8 px-4 py-12 sm:px-6 sm:py-16">
      {/* params and the catalog are request-time data under cacheComponents: both stay inside
          the boundary, so `next build` never needs store-api. */}
      <Suspense fallback={<CategorySkeleton />}>
        <CategoryProducts params={params} />
      </Suspense>
    </section>
  );
}

async function CategoryProducts({ params }: Pick<Props, "params">) {
  const { category: slug } = await params;
  const category = (await getCategories()).find((c) => c.slug === slug);
  if (!category) notFound();
  const products = await getProducts(category.slug);

  return (
    <>
      <div className="flex flex-col gap-2">
        <Link href="/" className="text-sm text-muted-foreground hover:underline underline-offset-4">
          All categories
        </Link>
        <h1 className="font-display text-4xl font-semibold tracking-tight">{category.title}</h1>
        <p className="text-muted-foreground">{category.blurb}</p>
      </div>
      {products.length > 0 ? (
        <ul className="grid grid-cols-2 gap-4 sm:gap-6 lg:grid-cols-4">
          {products.map((product) => (
            <li key={product.slug} className="flex">
              <ProductCard product={product} />
            </li>
          ))}
        </ul>
      ) : (
        <p className="text-muted-foreground">Nothing here right now. Check back soon.</p>
      )}
    </>
  );
}

function CategorySkeleton() {
  return (
    <>
      <div className="flex flex-col gap-3" aria-hidden>
        <div className="h-4 w-24 animate-pulse rounded bg-muted" />
        <div className="h-10 w-64 animate-pulse rounded bg-muted" />
        <div className="h-5 w-80 max-w-full animate-pulse rounded bg-muted" />
      </div>
      <ProductGridSkeleton />
    </>
  );
}
