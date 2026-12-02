const whole = new Intl.NumberFormat("en-US", { style: "currency", currency: "USD", maximumFractionDigits: 0 });
const cents = new Intl.NumberFormat("en-US", { style: "currency", currency: "USD" });

/** "$42" for whole dollars, "$42.50" otherwise. Prices are integer cents everywhere. */
export function formatPrice(priceCents: number): string {
  return (priceCents % 100 === 0 ? whole : cents).format(priceCents / 100);
}
