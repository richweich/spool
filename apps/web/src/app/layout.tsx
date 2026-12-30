import type { Metadata } from "next";
import { Fraunces, Inter } from "next/font/google";
import Link from "next/link";

import { ApiStatus } from "@/components/api-status";
import { CartBadge } from "@/components/cart-badge";
import { CartProvider } from "@/components/cart-provider";
import { DemoBanner } from "@/components/demo-banner";
import { Logo } from "@/components/logo";
import { SessionProvider } from "@/components/session-provider";
import { UserMenu } from "@/components/user-menu";

import "./globals.css";

const inter = Inter({ variable: "--font-inter", subsets: ["latin"] });
const fraunces = Fraunces({ variable: "--font-fraunces", subsets: ["latin"], weight: ["600"] });

export const metadata: Metadata = {
  title: { default: "Spool", template: "%s | Spool" },
  description: "Gifts for long-distance couples. For the miles in between.",
};

export default function RootLayout({ children }: LayoutProps<"/">) {
  return (
    <html lang="en" className={`${inter.variable} ${fraunces.variable} h-full antialiased`}>
      <body className="flex min-h-full flex-col">
        <SessionProvider>
          <CartProvider>
          <DemoBanner />
          <header className="border-b">
            <div className="mx-auto flex h-16 max-w-6xl items-center justify-between gap-4 px-4 sm:px-6">
              <Logo />
              <div className="flex min-w-0 items-center gap-2 sm:gap-3">
                <UserMenu />
                <CartBadge />
              </div>
            </div>
          </header>
          <main className="flex flex-1 flex-col">{children}</main>
          <footer className="border-t">
            <div className="mx-auto flex max-w-6xl flex-col gap-2 px-4 py-6 sm:flex-row sm:items-center sm:justify-between sm:px-6">
              <p className="text-sm text-muted-foreground">Spool is a demo store. No real orders.</p>
              <div className="flex flex-col gap-2 sm:flex-row sm:items-center sm:gap-6">
                <Link
                  href="/gift-cards"
                  className="self-start text-sm text-muted-foreground underline-offset-4 hover:text-foreground hover:underline sm:self-auto"
                >
                  Gift card balance
                </Link>
                <ApiStatus />
              </div>
            </div>
          </footer>
          </CartProvider>
        </SessionProvider>
      </body>
    </html>
  );
}
