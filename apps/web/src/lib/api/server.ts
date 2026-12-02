import createClient from "openapi-fetch";
import { cache } from "react";

import type { components, paths } from "./schema";

// Server components read the catalog from store-api directly (ADR-0003 allows reads), not
// through src/proxy.ts: this code already runs next to the API. Same STORE_API_URL as the proxy.
// These calls run at request time inside <Suspense> (cacheComponents): never during `next build`,
// which has no API to talk to.
const storeApi = createClient<paths>({
  baseUrl: process.env.STORE_API_URL ?? "http://localhost:8000",
  fetch: (request) => globalThis.fetch(request),
});

export type Category = components["schemas"]["CategoryOut"];
export type ProductSummary = components["schemas"]["ProductSummary"];
export type ProductDetail = components["schemas"]["ProductDetail"];

class StoreApiError extends Error {}

function fail(what: string, status: number): never {
  // Thrown errors render the nearest error.tsx ("couldn't load the shop"), not a broken page.
  throw new StoreApiError(`store-api ${what} answered ${status}`);
}

// cache(): one request per render even when the page and its metadata both ask.
export const getCategories = cache(async (): Promise<Category[]> => {
  const { data, response } = await storeApi.GET("/api/categories");
  return data ?? fail("GET /api/categories", response.status);
});

export const getProducts = cache(async (category: string): Promise<ProductSummary[]> => {
  const { data, response } = await storeApi.GET("/api/products", {
    params: { query: { category: category as Category["slug"] } },
  });
  if (response.status === 422) return []; // not a category: the page shows not-found
  return data ?? fail("GET /api/products", response.status);
});

/** The product, or null when there is no such (active) product. */
export const getProduct = cache(async (slug: string): Promise<ProductDetail | null> => {
  const { data, response } = await storeApi.GET("/api/products/{slug}", {
    params: { path: { slug } },
  });
  if (response.status === 404) return null;
  return data ?? fail("GET /api/products/{slug}", response.status);
});
