import { NextResponse, type NextRequest } from "next/server";

// Same-origin API (ADR-0003): the browser calls /api/* here and we forward it to store-api.
// This is a proxy, not a next.config rewrite, because rewrite destinations are frozen at
// `next build`; reading STORE_API_URL per request keeps one image deployable anywhere.
export function proxy(request: NextRequest) {
  const storeApiUrl = process.env.STORE_API_URL ?? "http://localhost:8000";
  const target = new URL(request.nextUrl.pathname + request.nextUrl.search, storeApiUrl);
  return NextResponse.rewrite(target);
}

export const config = {
  matcher: "/api/:path*",
};
