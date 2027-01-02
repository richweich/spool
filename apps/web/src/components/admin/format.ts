// How the admin pages write times: in UTC, like the API, so every admin reads the same time.

const day = new Intl.DateTimeFormat("en-US", {
  weekday: "short",
  month: "short",
  day: "numeric",
  timeZone: "UTC",
});
const dayAndTime = new Intl.DateTimeFormat("en-US", {
  month: "short",
  day: "numeric",
  hour: "numeric",
  minute: "2-digit",
  timeZone: "UTC",
  timeZoneName: "short",
});

/** "Mon, Jan 11": flower dates and the like, which are days, not moments. */
export function formatDay(value: string): string {
  return day.format(new Date(value.length === 10 ? `${value}T00:00:00Z` : value));
}

/** "Jan 14, 3:00 PM UTC": a moment. */
export function formatMoment(value: string): string {
  return dayAndTime.format(new Date(value));
}

/** "in 5 hours", "in 3 days", "2 hours ago": how far `value` is from `now`. */
export function fromNow(value: string, now: number): string {
  const minutes = Math.round((new Date(value).getTime() - now) / 60_000);
  const [amount, unit] =
    Math.abs(minutes) < 60
      ? [minutes, "minute" as const]
      : Math.abs(minutes) < 48 * 60
        ? [Math.round(minutes / 60), "hour" as const]
        : [Math.round(minutes / (24 * 60)), "day" as const];
  return relative.format(amount, unit);
}

const relative = new Intl.RelativeTimeFormat("en-US", { numeric: "auto" });

/** `brand_new_account_big_order` → "Brand new account big order": a rule name people read. */
export function ruleName(rule: string): string {
  const words = rule.replaceAll("_", " ");
  return words.charAt(0).toUpperCase() + words.slice(1);
}

const UNITS = ["minute", "hour", "day"] as const;
const units = Object.fromEntries(
  UNITS.map((unit) => [unit, new Intl.NumberFormat("en-US", { style: "unit", unit, unitDisplay: "long" })]),
) as Record<(typeof UNITS)[number], Intl.NumberFormat>;

/** "3 hours", "12 days": how long from `from` to `to`, in the largest unit that reads well. */
export function duration(from: string, to: string): string {
  const minutes = Math.max(0, Math.round((new Date(to).getTime() - new Date(from).getTime()) / 60_000));
  if (minutes < 1) return "less than a minute";
  if (minutes < 60) return units.minute.format(minutes);
  if (minutes < 48 * 60) return units.hour.format(Math.round(minutes / 60));
  return units.day.format(Math.round(minutes / (24 * 60)));
}

const BRANDS: Record<string, string> = {
  amex: "American Express",
  diners: "Diners Club",
  discover: "Discover",
  jcb: "JCB",
  mastercard: "Mastercard",
  unionpay: "UnionPay",
  visa: "Visa",
};

/** Stripe's `visa` → "Visa": card brands the way they write themselves. */
export function cardBrand(brand: string): string {
  return BRANDS[brand] ?? brand.charAt(0).toUpperCase() + brand.slice(1);
}

export type BlockKind = "card" | "device" | "user" | "address";

/** The order a reviewer reads them in, the same as the API's. */
export const BLOCK_KINDS: readonly BlockKind[] = ["card", "device", "user", "address"];

const KIND_NAMES: Record<BlockKind, string> = {
  card: "Card",
  device: "Device",
  user: "Account",
  address: "Address",
};

/** `user` → "Account": what a reviewer calls each kind of blocklist entry. */
export function blockKindName(kind: BlockKind): string {
  return KIND_NAMES[kind];
}
