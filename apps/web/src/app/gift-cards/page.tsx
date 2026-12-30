import type { Metadata } from "next";

import { GiftCardBalance } from "@/components/gift-card-balance";

export const metadata: Metadata = { title: "Gift card balance" };

export default function GiftCardBalancePage() {
  return <GiftCardBalance />;
}
