import Image from "next/image";

export default function Home() {
  return (
    <section className="mx-auto grid w-full max-w-6xl flex-1 content-start items-center gap-12 lg:content-center px-4 py-16 sm:px-6 sm:py-20 lg:grid-cols-[minmax(0,1fr)_auto]">
      <div className="flex flex-col gap-6">
        <h1 className="max-w-2xl font-display text-5xl font-semibold tracking-tight sm:text-6xl">
          For the miles in between.
        </h1>
        <p className="max-w-xl text-lg text-muted-foreground">
          Gifts, voice notes and little surprises for someone who lives far away. Send them to
          their door, or split one between two cities.
        </p>
        <p className="text-sm text-muted-foreground">The catalog opens soon.</p>
      </div>
      <Image
        src="/brand/mark.svg"
        alt=""
        width={320}
        height={320}
        priority
        className="hidden lg:block"
      />
    </section>
  );
}
