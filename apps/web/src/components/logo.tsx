import Image from "next/image";
import Link from "next/link";

export function Logo() {
  return (
    <Link href="/" className="flex shrink-0 items-center gap-2 rounded-md" aria-label="Spool home">
      <Image src="/brand/mark.svg" alt="" width={40} height={40} priority />
      <span className="font-display text-2xl font-semibold tracking-[-0.01em]">spool</span>
    </Link>
  );
}
