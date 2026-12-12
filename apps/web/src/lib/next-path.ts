const BASE = "https://spool.invalid";

/**
 * Where to go after logging in, from a `?next=` parameter: a path on this site, or null.
 * Anything that would leave the site ("//evil.example", "/\evil.example", "https://...") is
 * refused, so a link to /login can't be used to bounce a customer to a lookalike store.
 */
export function safeNextPath(value: string | null | undefined): string | null {
  if (!value?.startsWith("/")) return null;
  try {
    const url = new URL(value, BASE);
    return url.origin === BASE ? `${url.pathname}${url.search}${url.hash}` : null;
  } catch {
    return null;
  }
}

/** `path` with `?next=` set, so the page that sends a visitor to log in gets them back. */
export function withNext(path: string, next: string | null): string {
  return next ? `${path}?${new URLSearchParams({ next })}` : path;
}
