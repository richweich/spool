import type { Metadata } from "next";
import Image from "next/image";
import Link from "next/link";
import { notFound } from "next/navigation";
import { Suspense } from "react";

import { getCategories, getProduct } from "@/lib/api/server";
import { formatPrice } from "@/lib/money";

type Props = PageProps<"/p/[slug]">;

export async function generateMetadata({ params }: Props): Promise<Metadata> {
  const product = await getProduct((await params).slug);
  return product
    ? { title: product.title, description: product.description }
    : { title: "Not found" };
}

export default function ProductPage({ params }: Props) {
  return (
    <section className="mx-auto w-full max-w-6xl px-4 py-12 sm:px-6 sm:py-16">
      <Suspense fallback={<ProductSkeleton />}>
        <ProductDetails params={params} />
      </Suspense>
    </section>
  );
}

const PERSONALIZATION = {
  none: null,
  engraving: "Add an engraving at checkout.",
  voice: "Record a message of up to 30 seconds at checkout.",
} as const;

const FULFILLMENT = {
  ship: "Ships to anywhere we deliver, with an optional gift message.",
  flowers: "Delivered by a local florist on the date you choose.",
  digital: "Emailed to them instantly, or on the date you choose.",
} as const;

async function ProductDetails({ params }: Pick<Props, "params">) {
  const product = await getProduct((await params).slug);
  if (!product) notFound();
  const category = (await getCategories()).find((c) => c.slug === product.category);

  return (
    <div className="grid gap-8 md:grid-cols-2 md:gap-12">
      <div className="overflow-hidden rounded-2xl border bg-muted">
        <Image
          src={product.image}
          alt=""
          width={480}
          height={360}
          priority
          className="h-auto w-full"
        />
      </div>
      <div className="flex flex-col gap-5 md:py-4">
        {category && (
          <Link
            href={`/c/${category.slug}`}
            className="text-sm text-muted-foreground hover:underline underline-offset-4"
          >
            {category.title}
          </Link>
        )}
        <div className="flex flex-col gap-2">
          <h1 className="font-display text-4xl font-semibold tracking-tight">{product.title}</h1>
          <p className="text-xl">
            {formatPrice(product.price_cents)}
            {product.is_pair && (
              <span className="text-base text-muted-foreground"> for the pair</span>
            )}
          </p>
        </div>
        <p className="text-muted-foreground">{product.description}</p>
        <ul className="flex flex-col gap-1 text-sm text-muted-foreground">
          {product.is_pair && <li>One for you, one for them.</li>}
          {PERSONALIZATION[product.personalization] && (
            <li>{PERSONALIZATION[product.personalization]}</li>
          )}
          <li>{FULFILLMENT[product.fulfillment]}</li>
        </ul>
        <p className="rounded-lg bg-muted px-4 py-3 text-sm">
          Ordering opens soon. This is a demo store; nothing is for sale.
        </p>
      </div>
    </div>
  );
}

function ProductSkeleton() {
  return (
    <div className="grid gap-8 md:grid-cols-2 md:gap-12" aria-hidden>
      <div className="aspect-[4/3] animate-pulse rounded-2xl bg-muted" />
      <div className="flex flex-col gap-4 md:py-4">
        <div className="h-4 w-24 animate-pulse rounded bg-muted" />
        <div className="h-10 w-2/3 animate-pulse rounded bg-muted" />
        <div className="h-6 w-20 animate-pulse rounded bg-muted" />
        <div className="h-16 w-full animate-pulse rounded bg-muted" />
      </div>
    </div>
  );
}
